"""Deterministic, snapshot-scoped repository source classification engine (Stage 2C-2)."""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from typing import Iterable

from app.github.classifier.category_detector import categorize_file
from app.github.classifier.language_detector import detect_language
from app.github.classifier.models import (
    BYTE_METRIC_BASIS,
    CLASSIFIER_VERSION,
    HEADER_INSPECT_MAX_BYTES,
    MANIFEST_INSPECT_MAX_BYTES,
    CANONICAL_CATEGORIES,
    ClassifiableFileInput,
    FileClassificationResult,
    LanguageBreakdownItem,
    RepositoryClassificationSummary,
    TechSignalItem,
)
from app.github.classifier.rules import NON_SOURCE_PRIMARY_FALLBACK_CATEGORIES
from app.github.classifier.stack_detector import (
    is_manifest_or_stack_file,
    parse_manifest_signals,
)
from app.services.storage_service import StorageBackend, StorageError

logger = logging.getLogger("raiha.github.classifier")

_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def _select_primary_language(
    results: list[FileClassificationResult],
) -> str | None:
    """Select dominant non-generated language by sanitized byte weight and precedence."""

    def _winner(allowed_categories: frozenset[str]) -> str | None:
        byte_totals: Counter[str] = Counter()
        file_totals: Counter[str] = Counter()
        for item in results:
            if (
                item.classification_status == "classified"
                and not item.is_generated
                and item.primary_language is not None
                and item.file_category in allowed_categories
            ):
                byte_totals[item.primary_language] += item.sanitized_size_bytes
                file_totals[item.primary_language] += 1
        if not file_totals:
            return None
        ranked = sorted(
            file_totals.keys(),
            key=lambda lang: (-byte_totals[lang], -file_totals[lang], lang.lower(), lang),
        )
        return ranked[0]

    source_winner = _winner(frozenset({"source"}))
    if source_winner is not None:
        return source_winner

    fallback_winner = _winner(NON_SOURCE_PRIMARY_FALLBACK_CATEGORIES)
    if fallback_winner is not None:
        return fallback_winner

    return _winner(frozenset({"documentation"}))


def _build_tech_signal_list(
    counts: Counter[str], *, category: str
) -> list[TechSignalItem]:
    if not counts:
        return []
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower(), kv[0]))
    return [
        TechSignalItem(
            name=name,
            category=category,
            confidence="high",
            evidence_count=count,
        )
        for name, count in ordered
    ]


class RepositoryClassificationEngine:
    """Deterministic Stage 2C classifier operating strictly on Stage 2B sanitized storage."""

    def __init__(
        self,
        *,
        classifier_version: str = CLASSIFIER_VERSION,
        header_max_bytes: int = HEADER_INSPECT_MAX_BYTES,
        manifest_max_bytes: int = MANIFEST_INSPECT_MAX_BYTES,
    ) -> None:
        self.classifier_version = classifier_version
        self.header_max_bytes = header_max_bytes
        self.manifest_max_bytes = manifest_max_bytes

    def classify_file(
        self,
        file_entry: ClassifiableFileInput,
        *,
        storage: StorageBackend,
    ) -> tuple[FileClassificationResult, list[str], Any]:
        """Classify a single snapshot file deterministically using Stage 2C-2 rules."""
        return self._classify_one(file_entry, storage=storage)

    def extract_manifest_signals(
        self,
        file_entry: ClassifiableFileInput,
        *,
        storage: StorageBackend,
    ) -> tuple[Any, list[str]]:
        """Verify and safely extract stack signals from a manifest/config file."""
        if (
            file_entry.retrieval_status != "retrieved"
            or file_entry.redaction_status not in ("clean", "redacted")
            or not is_manifest_or_stack_file(file_entry.path)
        ):
            return None, []

        is_empty = (
            file_entry.sanitized_storage_key is None
            and file_entry.sanitized_size_bytes == 0
            and file_entry.sanitized_sha256 in (None, _EMPTY_SHA256)
        )
        if is_empty:
            signals = parse_manifest_signals(file_entry.path, b"")
            return signals, ([signals.partial_reason] if signals.partial_reason else [])

        if (
            file_entry.sanitized_size_bytes is not None
            and file_entry.sanitized_size_bytes > self.manifest_max_bytes
        ):
            return None, ["MANIFEST_OVERSIZE_SKIPPED"]

        if (
            not file_entry.sanitized_storage_key
            or not file_entry.sanitized_sha256
            or not storage.verify_sha256(file_entry.sanitized_storage_key, file_entry.sanitized_sha256)
        ):
            return None, ["MISSING_OR_CORRUPT_SANITIZED_FILE"]

        try:
            raw_manifest = storage.read_bytes_bounded(
                file_entry.sanitized_storage_key, self.manifest_max_bytes
            )
        except StorageError:
            return None, ["MISSING_OR_CORRUPT_SANITIZED_FILE"]

        signals = parse_manifest_signals(file_entry.path, raw_manifest)
        return signals, ([signals.partial_reason] if signals.partial_reason else [])

    def summarize_results(
        self,
        file_results: Iterable[FileClassificationResult],
        *,
        signals: Iterable[Any] = (),
        partial_reasons: Iterable[str] = (),
    ) -> RepositoryClassificationSummary:
        """Aggregate pre-classified file records and manifest signals deterministically."""
        ordered_results = sorted(
            file_results, key=lambda item: (item.path, str(item.file_id))
        )
        partial_reasons_set = set(partial_reasons)

        category_counts: Counter[str] = Counter({cat: 0 for cat in CANONICAL_CATEGORIES})
        classified_count = 0
        metadata_only_count = 0
        skipped_count = 0
        blocked_or_quarantined_count = 0
        unclassified_count = 0
        ambiguous_count = 0

        test_files_count = 0
        config_files_count = 0
        infra_files_count = 0
        doc_files_count = 0
        build_files_count = 0
        manifest_files_count = 0
        generated_files_count = 0

        lang_bytes: Counter[str] = Counter()
        lang_files: Counter[str] = Counter()

        for result in ordered_results:
            if result.is_ambiguous:
                ambiguous_count += 1

            status = result.classification_status
            if status == "classified":
                classified_count += 1
            elif status == "metadata_only":
                metadata_only_count += 1
            elif status == "skipped":
                skipped_count += 1
            elif status == "blocked_or_quarantined":
                blocked_or_quarantined_count += 1
            else:
                unclassified_count += 1

            category_counts[result.file_category] += 1

            if result.is_test:
                test_files_count += 1
            if result.is_config:
                config_files_count += 1
            if result.is_infrastructure:
                infra_files_count += 1
            if result.is_documentation:
                doc_files_count += 1
            if result.is_build:
                build_files_count += 1
            if result.is_manifest:
                manifest_files_count += 1
            if result.is_generated:
                generated_files_count += 1

            if (
                status == "classified"
                and not result.is_generated
                and result.primary_language is not None
            ):
                lang_bytes[result.primary_language] += result.sanitized_size_bytes
                lang_files[result.primary_language] += 1

        framework_counts: Counter[str] = Counter()
        runtime_counts: Counter[str] = Counter()
        build_tool_counts: Counter[str] = Counter()
        ci_infra_counts: Counter[str] = Counter()

        for sig in signals:
            if sig is None:
                continue
            for fw in sig.frameworks:
                framework_counts[fw] += 1
            for rt in sig.runtimes:
                runtime_counts[rt] += 1
            for bt in sig.build_tools:
                build_tool_counts[bt] += 1
            for ci in sig.ci_infra:
                ci_infra_counts[ci] += 1

        total_sanitized_lang_bytes = sum(lang_bytes.values())
        language_breakdown = [
            LanguageBreakdownItem(
                language=lang,
                files_count=lang_files[lang],
                bytes=lang_bytes[lang],
                percentage=(
                    round((lang_bytes[lang] / total_sanitized_lang_bytes) * 100.0, 2)
                    if total_sanitized_lang_bytes > 0
                    else 0.0
                ),
            )
            for lang in sorted(
                lang_files.keys(),
                key=lambda l: (-lang_bytes[l], -lang_files[l], l.lower(), l),
            )
        ]

        primary_language = _select_primary_language(ordered_results)

        return RepositoryClassificationSummary(
            classifier_version=self.classifier_version,
            byte_metric_basis=BYTE_METRIC_BASIS,
            total_files_evaluated=len(ordered_results),
            classified_files_count=classified_count,
            metadata_only_files_count=metadata_only_count,
            deliberately_skipped_count=skipped_count,
            blocked_or_quarantined_count=blocked_or_quarantined_count,
            failed_or_unclassified_count=unclassified_count,
            ambiguous_files_count=ambiguous_count,
            source_files_count=category_counts["source"],
            test_files_count=test_files_count,
            config_files_count=config_files_count,
            infra_files_count=infra_files_count,
            doc_files_count=doc_files_count,
            build_files_count=build_files_count,
            manifest_files_count=manifest_files_count,
            generated_files_count=generated_files_count,
            primary_language=primary_language,
            sanitized_bytes_classified=total_sanitized_lang_bytes,
            language_breakdown=language_breakdown,
            category_breakdown=dict(sorted(category_counts.items())),
            detected_frameworks=_build_tech_signal_list(framework_counts, category="framework"),
            detected_runtimes=_build_tech_signal_list(runtime_counts, category="runtime"),
            detected_build_tools=_build_tech_signal_list(build_tool_counts, category="build_tool"),
            detected_ci_infra=_build_tech_signal_list(ci_infra_counts, category="ci_infra"),
            partial_reasons=sorted(partial_reasons_set),
            file_results=ordered_results,
        )

    def classify_snapshot(
        self,
        files: Iterable[ClassifiableFileInput],
        *,
        storage: StorageBackend,
    ) -> RepositoryClassificationSummary:
        ordered_files = sorted(files, key=lambda item: (item.path, str(item.file_id)))
        results: list[FileClassificationResult] = []
        partial_reasons_set: set[str] = set()
        signals_list: list[Any] = []

        for file_entry in ordered_files:
            result, row_partial_reasons, sig = self._classify_one(
                file_entry, storage=storage
            )
            results.append(result)
            partial_reasons_set.update(row_partial_reasons)
            if sig is not None:
                signals_list.append(sig)

        return self.summarize_results(
            results,
            signals=signals_list,
            partial_reasons=partial_reasons_set,
        )

    def _classify_one(
        self,
        f: ClassifiableFileInput,
        *,
        storage: StorageBackend,
    ) -> tuple[FileClassificationResult, list[str], Any]:
        # 1. Never read blocked or quarantined entries
        if f.redaction_status in ("blocked", "quarantined") or f.skip_reason == "sensitive_file_policy":
            cat = categorize_file(
                f.path,
                primary_language=None,
                is_blocked_or_quarantined=True,
            )
            return (
                FileClassificationResult(
                    file_id=f.file_id,
                    path=f.path,
                    classification_status="blocked_or_quarantined",
                    primary_language=None,
                    file_category=cat.file_category,
                    is_test=cat.is_test,
                    is_config=cat.is_config,
                    is_infrastructure=cat.is_infrastructure,
                    is_documentation=cat.is_documentation,
                    is_build=cat.is_build,
                    is_manifest=cat.is_manifest,
                    is_generated=cat.is_generated,
                    detection_method="metadata_only",
                    confidence="high",
                    classifier_version=self.classifier_version,
                ),
                [],
                None,
            )

        # 2. Non-retrieved files rely strictly on safe metadata (zero disk reads)
        if f.retrieval_status != "retrieved" or f.redaction_status not in ("clean", "redacted"):
            if f.is_symlink or f.git_mode == "120000" or f.skip_reason == "symlink":
                return (
                    FileClassificationResult(
                        file_id=f.file_id,
                        path=f.path,
                        classification_status="metadata_only",
                        primary_language=None,
                        file_category="unclassified",
                        is_test=False,
                        is_config=False,
                        is_infrastructure=False,
                        is_documentation=False,
                        is_build=False,
                        is_manifest=False,
                        is_generated=False,
                        detection_method="metadata_only",
                        confidence="high",
                        classifier_version=self.classifier_version,
                    ),
                    [],
                    None,
                )

            if f.is_submodule or f.git_mode == "160000" or f.skip_reason == "submodule":
                return (
                    FileClassificationResult(
                        file_id=f.file_id,
                        path=f.path,
                        classification_status="metadata_only",
                        primary_language=None,
                        file_category="unclassified",
                        is_test=False,
                        is_config=False,
                        is_infrastructure=False,
                        is_documentation=False,
                        is_build=False,
                        is_manifest=False,
                        is_generated=False,
                        detection_method="metadata_only",
                        confidence="high",
                        classifier_version=self.classifier_version,
                    ),
                    [],
                    None,
                )

            if f.skip_reason == "binary_file" or (f.is_binary and f.skip_reason != "binary_content"):
                return (
                    FileClassificationResult(
                        file_id=f.file_id,
                        path=f.path,
                        classification_status="metadata_only",
                        primary_language=None,
                        file_category="binary_or_asset",
                        is_test=False,
                        is_config=False,
                        is_infrastructure=False,
                        is_documentation=False,
                        is_build=False,
                        is_manifest=False,
                        is_generated=False,
                        detection_method="metadata_only",
                        confidence="high",
                        classifier_version=self.classifier_version,
                    ),
                    [],
                    None,
                )

            if f.skip_reason in ("lock_file", "oversize", "minified_or_generated"):
                lang_res = detect_language(f.path, metadata_only=True)
                cat = categorize_file(f.path, primary_language=lang_res.primary_language)
                return (
                    FileClassificationResult(
                        file_id=f.file_id,
                        path=f.path,
                        classification_status="metadata_only",
                        primary_language=lang_res.primary_language,
                        file_category=cat.file_category,
                        is_test=cat.is_test,
                        is_config=cat.is_config,
                        is_infrastructure=cat.is_infrastructure,
                        is_documentation=cat.is_documentation,
                        is_build=cat.is_build,
                        is_manifest=cat.is_manifest,
                        is_generated=cat.is_generated,
                        detection_method="metadata_only",
                        confidence="high" if f.skip_reason in ("lock_file", "minified_or_generated") else "low",
                        classifier_version=self.classifier_version,
                        is_ambiguous=lang_res.is_ambiguous,
                    ),
                    [],
                    None,
                )

            # All other deliberately skipped or failed retrieval states
            is_bin_content = f.is_binary or f.skip_reason == "binary_content"
            return (
                FileClassificationResult(
                    file_id=f.file_id,
                    path=f.path,
                    classification_status="skipped",
                    primary_language=None,
                    file_category="binary_or_asset" if is_bin_content else "unclassified",
                    is_test=False,
                    is_config=False,
                    is_infrastructure=False,
                    is_documentation=False,
                    is_build=False,
                    is_manifest=False,
                    is_generated=False,
                    detection_method="metadata_only",
                    confidence="low",
                    classifier_version=self.classifier_version,
                ),
                [],
                None,
            )

        # 3. Retrieved verified binary assets: verify SHA-256 ONLY, never decode as UTF-8
        if f.is_binary:
            sanitized_bytes_len = max(0, int(f.sanitized_size_bytes or 0))
            if (
                not f.sanitized_storage_key
                or not f.sanitized_sha256
                or not storage.verify_sha256(f.sanitized_storage_key, f.sanitized_sha256)
            ):
                logger.warning(
                    "Skipping unreadable/unverified binary asset file_id=%s during classification.",
                    f.file_id,
                )
                return self._unclassified_corrupt_result(f)
            return (
                FileClassificationResult(
                    file_id=f.file_id,
                    path=f.path,
                    classification_status="classified",
                    primary_language=None,
                    file_category="binary_or_asset",
                    is_test=False,
                    is_config=False,
                    is_infrastructure=False,
                    is_documentation=False,
                    is_build=False,
                    is_manifest=False,
                    is_generated=False,
                    detection_method="metadata_only",
                    confidence="high",
                    classifier_version=self.classifier_version,
                    sanitized_size_bytes=sanitized_bytes_len,
                ),
                [],
                None,
            )

        # 4. Retrieved sanitized text file: verify SHA-256 strictly BEFORE any read
        is_empty_retrieved = (
            f.sanitized_storage_key is None
            and f.sanitized_size_bytes == 0
            and f.sanitized_sha256 in (None, _EMPTY_SHA256)
        )
        sanitized_bytes_len = max(0, int(f.sanitized_size_bytes or 0))
        partial_reasons: list[str] = []

        if is_empty_retrieved:
            header_text = ""
            manifest_raw_bytes: bytes | None = b""
        else:
            if (
                not f.sanitized_storage_key
                or not f.sanitized_sha256
                or not storage.verify_sha256(f.sanitized_storage_key, f.sanitized_sha256)
            ):
                logger.warning(
                    "Skipping unreadable/unverified sanitized file_id=%s during classification.",
                    f.file_id,
                )
                return self._unclassified_corrupt_result(f)

            try:
                header_bytes = storage.read_bytes_bounded(
                    f.sanitized_storage_key, self.header_max_bytes
                )
            except StorageError:
                logger.warning(
                    "Storage read failure for verified key on file_id=%s.",
                    f.file_id,
                )
                return self._unclassified_corrupt_result(f)

            header_text = header_bytes.decode("utf-8", errors="replace")
            manifest_raw_bytes = None
            if is_manifest_or_stack_file(f.path):
                if (
                    f.sanitized_size_bytes is not None
                    and f.sanitized_size_bytes > self.manifest_max_bytes
                ):
                    partial_reasons.append("MANIFEST_OVERSIZE_SKIPPED")
                else:
                    try:
                        manifest_raw_bytes = storage.read_bytes_bounded(
                            f.sanitized_storage_key, self.manifest_max_bytes
                        )
                    except StorageError:
                        return self._unclassified_corrupt_result(f)

        lang_res = detect_language(f.path, header_text=header_text, metadata_only=False)
        cat = categorize_file(
            f.path,
            primary_language=lang_res.primary_language,
            header_text=header_text,
        )

        signals = None
        if is_manifest_or_stack_file(f.path) and "MANIFEST_OVERSIZE_SKIPPED" not in partial_reasons:
            signals = parse_manifest_signals(f.path, manifest_raw_bytes)
            if signals.partial_reason:
                partial_reasons.append(signals.partial_reason)

        if lang_res.primary_language is None and cat.file_category == "unclassified":
            classification_status = "unclassified"
        else:
            classification_status = "classified"

        return (
            FileClassificationResult(
                file_id=f.file_id,
                path=f.path,
                classification_status=classification_status,
                primary_language=lang_res.primary_language,
                file_category=cat.file_category,
                is_test=cat.is_test,
                is_config=cat.is_config,
                is_infrastructure=cat.is_infrastructure,
                is_documentation=cat.is_documentation,
                is_build=cat.is_build,
                is_manifest=cat.is_manifest,
                is_generated=cat.is_generated,
                detection_method=lang_res.detection_method,
                confidence=lang_res.confidence,
                classifier_version=self.classifier_version,
                is_ambiguous=lang_res.is_ambiguous,
                sanitized_size_bytes=sanitized_bytes_len,
            ),
            partial_reasons,
            signals,
        )

    def _unclassified_corrupt_result(
        self, f: ClassifiableFileInput
    ) -> tuple[FileClassificationResult, list[str], None]:
        return (
            FileClassificationResult(
                file_id=f.file_id,
                path=f.path,
                classification_status="unclassified",
                primary_language=None,
                file_category="unclassified",
                is_test=False,
                is_config=False,
                is_infrastructure=False,
                is_documentation=False,
                is_build=False,
                is_manifest=False,
                is_generated=False,
                detection_method="fallback",
                confidence="low",
                classifier_version=self.classifier_version,
                is_ambiguous=False,
                sanitized_size_bytes=0,
            ),
            ["MISSING_OR_CORRUPT_SANITIZED_FILE"],
            None,
        )

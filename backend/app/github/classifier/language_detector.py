"""Deterministic programming-language identification without ASTs or LLMs."""

from __future__ import annotations

import posixpath

from app.github.classifier.models import LanguageDetectionResult
from app.github.classifier.rules import (
    AMBIGUOUS_EXTENSIONS,
    EXACT_FILENAME_LANGUAGES,
    EXTENSION_LANGUAGES,
    SHEBANG_EXECUTABLES,
)


def _extract_shebang_language(header_text: str) -> str | None:
    if not header_text.startswith("#!"):
        return None
    first_line = header_text.splitlines()[0][:256].strip()
    if not first_line.startswith("#!"):
        return None
    cmdline = first_line[2:].strip()
    if not cmdline:
        return None

    parts = cmdline.split()
    exe = posixpath.basename(parts[0]).lower()
    if exe == "env" and len(parts) > 1:
        idx = 1
        while idx < len(parts) and parts[idx].startswith("-"):
            idx += 1
        if idx < len(parts):
            exe = posixpath.basename(parts[idx]).lower()

    if exe in SHEBANG_EXECUTABLES:
        return SHEBANG_EXECUTABLES[exe]
    if exe.startswith("python"):
        return "Python"
    return None


def _disambiguate_h(header_text: str) -> str | None:
    objc_markers = ("@interface", "@protocol", "@property", "#import <Foundation", "#import \"")
    if any(marker in header_text for marker in objc_markers):
        return "Objective-C"

    cpp_markers = (
        "namespace ",
        "template<",
        "template <",
        "class ",
        "std::",
        "constexpr ",
        "#include <iostream>",
        "#include <vector>",
        "#include <string>",
        "#include <memory>",
    )
    if any(marker in header_text for marker in cpp_markers):
        return "C++"

    c_markers = (
        "#include <stdio.h>",
        "#include <stdlib.h>",
        "#include <stdint.h>",
        "typedef struct",
    )
    if any(marker in header_text for marker in c_markers):
        return "C"
    return None


def _disambiguate_m(header_text: str) -> str | None:
    objc_markers = ("@interface", "@implementation", "@property", "#import ", "@end")
    if any(marker in header_text for marker in objc_markers):
        return "Objective-C"
    return None


def _disambiguate_pl(header_text: str) -> str | None:
    perl_markers = ("use strict;", "use warnings;", "my $", "package ")
    if any(marker in header_text for marker in perl_markers):
        return "Perl"
    return None


def _heuristic_extensionless(header_text: str) -> str | None:
    stripped = header_text.lstrip()
    if not stripped:
        return None
    lower_head = stripped[:256].lower()
    if lower_head.startswith("<?php"):
        return "PHP"
    if lower_head.startswith("<!doctype html") or lower_head.startswith("<html"):
        return "HTML"
    if lower_head.startswith("<?xml "):
        return "XML"
    return None


def detect_language(
    path: str,
    *,
    header_text: str | None = None,
    metadata_only: bool = False,
) -> LanguageDetectionResult:
    """Detect programming or markup language deterministically from path and bounded header."""
    filename = posixpath.basename(path)
    filename_lower = filename.lower()

    # 1. Exact filenames (including Dockerfile.* variants)
    if filename_lower in EXACT_FILENAME_LANGUAGES:
        return LanguageDetectionResult(
            primary_language=EXACT_FILENAME_LANGUAGES[filename_lower],
            detection_method="exact_filename",
            confidence="high",
        )
    if filename_lower.startswith("dockerfile.") or filename_lower.endswith(".dockerfile"):
        return LanguageDetectionResult(
            primary_language="Dockerfile",
            detection_method="exact_filename",
            confidence="high",
        )

    # 2. Unambiguous file extensions
    _, ext = posixpath.splitext(filename_lower)
    if ext in EXTENSION_LANGUAGES:
        return LanguageDetectionResult(
            primary_language=EXTENSION_LANGUAGES[ext],
            detection_method="extension",
            confidence="low" if metadata_only else "high",
        )

    # Without sanitized content inspection (metadata-only/skipped), stay conservative
    if header_text is None:
        return LanguageDetectionResult(
            primary_language=None,
            detection_method="metadata_only" if metadata_only else "fallback",
            confidence="low",
            is_ambiguous=ext in AMBIGUOUS_EXTENSIONS,
        )

    # 3. Shebang takes priority for scripts regardless of ambiguity/lack of extension
    shebang_lang = _extract_shebang_language(header_text)
    if shebang_lang is not None:
        return LanguageDetectionResult(
            primary_language=shebang_lang,
            detection_method="shebang",
            confidence="high",
        )

    # 4. Bounded conservative disambiguation for .h, .m, .pl
    if ext == ".h":
        resolved = _disambiguate_h(header_text)
        if resolved is not None:
            return LanguageDetectionResult(
                primary_language=resolved,
                detection_method="content_heuristic",
                confidence="medium",
            )
        return LanguageDetectionResult(
            primary_language=None,
            detection_method="fallback",
            confidence="low",
            is_ambiguous=True,
        )

    if ext == ".m":
        resolved = _disambiguate_m(header_text)
        if resolved is not None:
            return LanguageDetectionResult(
                primary_language=resolved,
                detection_method="content_heuristic",
                confidence="medium",
            )
        return LanguageDetectionResult(
            primary_language=None,
            detection_method="fallback",
            confidence="low",
            is_ambiguous=True,
        )

    if ext == ".pl":
        resolved = _disambiguate_pl(header_text)
        if resolved is not None:
            return LanguageDetectionResult(
                primary_language=resolved,
                detection_method="content_heuristic",
                confidence="medium",
            )
        return LanguageDetectionResult(
            primary_language=None,
            detection_method="fallback",
            confidence="low",
            is_ambiguous=True,
        )

    # 5. Conservative content-header heuristic for extensionless files only
    if not ext:
        inferred = _heuristic_extensionless(header_text)
        if inferred is not None:
            return LanguageDetectionResult(
                primary_language=inferred,
                detection_method="content_heuristic",
                confidence="medium",
            )

    return LanguageDetectionResult(
        primary_language=None,
        detection_method="fallback",
        confidence="low",
        is_ambiguous=False,
    )

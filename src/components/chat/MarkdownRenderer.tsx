"use client";

import React, { useState } from "react";
import { Check, Copy } from "lucide-react";
import {
  parseInlineTokens,
  parseMarkdownBlocks,
  type InlineToken,
  type MarkdownListItem,
  type TableAlignment,
} from "@/lib/chat/markdownParser";

function renderInlineTokens(tokens: InlineToken[], keyPrefix: string): React.ReactNode[] {
  return tokens.map((token, idx) => {
    const key = `${keyPrefix}-${idx}`;
    switch (token.type) {
      case "bold":
        return (
          <strong key={key} className="font-semibold text-[var(--text-strong)]">
            {renderInlineTokens(token.children, key)}
          </strong>
        );
      case "italic":
        return (
          <em key={key} className="italic text-[var(--text-secondary)]">
            {renderInlineTokens(token.children, key)}
          </em>
        );
      case "bold_italic":
        return (
          <strong key={key} className="font-semibold italic text-[var(--text-strong)]">
            {renderInlineTokens(token.children, key)}
          </strong>
        );
      case "code":
        return (
          <code
            key={key}
            className="rounded border border-[var(--border-default)] bg-[var(--bg-recessed)] px-1.5 py-0.5 font-mono text-[12px] text-[var(--text-secondary)]"
          >
            {token.value}
          </code>
        );
      case "link":
        if (!token.href) {
          return <React.Fragment key={key}>{token.label}</React.Fragment>;
        }
        return (
          <a
            key={key}
            href={token.href}
            target={token.href.startsWith("#") ? undefined : "_blank"}
            rel={token.href.startsWith("#") ? undefined : "noopener noreferrer"}
            className="font-medium text-[var(--text-strong)] underline decoration-[var(--text-muted)] underline-offset-2 transition-colors hover:decoration-[var(--text-strong)]"
          >
            {token.label}
          </a>
        );
      case "citation":
        return (
          <span
            key={key}
            className="font-mono text-[11.5px] font-semibold text-[var(--text-primary)]"
          >
            {token.label}
          </span>
        );
      default:
        return <React.Fragment key={key}>{token.value}</React.Fragment>;
    }
  });
}

export function renderInlineMarkdown(text: string): React.ReactNode {
  return renderInlineTokens(parseInlineTokens(text), "inl");
}

function highlightCodeLine(line: string): React.ReactNode {
  // Lightweight theme-aware syntax highlighter for JS/TS/Python snippets
  const trimmed = line.trimStart();
  if (trimmed.startsWith("//") || trimmed.startsWith("#")) {
    return <span className="text-[var(--text-muted)] italic">{line}</span>;
  }

  const parts = line.split(
    /(\b(?:import|from|export|const|let|async|await|def|return|describe|it|expect|class|type|interface)\b|"[^"]*"|'[^']*'|`[^`]*`)/g
  );

  return parts.map((part, i) => {
    if (
      /^(import|from|export|const|let|async|await|def|return|describe|it|expect|class|type|interface)$/.test(
        part
      )
    ) {
      return (
        <span key={i} className="font-medium text-[var(--text-strong)]">
          {part}
        </span>
      );
    }
    if (
      (part.startsWith('"') && part.endsWith('"')) ||
      (part.startsWith("'") && part.endsWith("'")) ||
      (part.startsWith("`") && part.endsWith("`"))
    ) {
      return (
        <span key={i} className="text-[var(--code-string-text)]">
          {part}
        </span>
      );
    }
    return <React.Fragment key={i}>{part}</React.Fragment>;
  });
}

function CodeBlock({ language, code }: { language: string; code: string }) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    await navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  }

  return (
    <div className="my-3 overflow-hidden rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-code)]">
      <div className="flex items-center justify-between border-b border-[var(--border-divider)] bg-[var(--bg-code-header)] px-3.5 py-2">
        <span className="font-mono text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
          {language || "code"}
        </span>
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-[11px] text-[var(--text-body)] hover:bg-[var(--bg-surface)] hover:text-[var(--text-strong)] cursor-pointer"
        >
          {copied ? (
            <>
              <Check className="h-3 w-3 text-[#10B981]" />
              <span>Copied</span>
            </>
          ) : (
            <>
              <Copy className="h-3 w-3" />
              <span>Copy</span>
            </>
          )}
        </button>
      </div>
      <pre className="overflow-x-auto p-3.5 font-mono text-[12.5px] leading-relaxed text-[var(--text-secondary)]">
        <code>
          {code.split("\n").map((line, idx) => (
            <div key={idx}>{highlightCodeLine(line) || "\u00A0"}</div>
          ))}
        </code>
      </pre>
    </div>
  );
}

function ListItemsView({
  items,
  ordered,
  depth = 0,
  keyPrefix,
}: {
  items: MarkdownListItem[];
  ordered: boolean;
  depth?: number;
  keyPrefix: string;
}) {
  const ListTag = ordered ? "ol" : "ul";
  const spacingClass =
    depth === 0 ? "my-2 space-y-1.5" : "mt-1.5 space-y-1 pl-5";

  return (
    <ListTag className={spacingClass}>
      {items.map((item, idx) => {
        const itemKey = `${keyPrefix}-${idx}`;
        const childOrdered =
          item.children.length > 0 ? item.children[0].ordered : false;

        return (
          <li
            key={itemKey}
            className="text-[13.5px] leading-relaxed text-[var(--text-secondary)]"
          >
            <div className="flex items-start gap-2.5 pl-1">
              {item.ordered ? (
                <span className="min-w-[1.25rem] shrink-0 font-mono text-[12.5px] font-medium tabular-nums text-[var(--text-body)]">
                  {item.markerNumber ?? idx + 1}.
                </span>
              ) : (
                <span
                  className={`mt-[8px] h-1.5 w-1.5 shrink-0 rounded-full ${
                    depth > 0
                      ? "border border-[var(--text-body)]"
                      : "bg-[var(--text-secondary)]"
                  }`}
                />
              )}
              <div className="min-w-0 flex-1">
                <span>{renderInlineMarkdown(item.text)}</span>
                {item.children.length > 0 && (
                  <ListItemsView
                    items={item.children}
                    ordered={childOrdered}
                    depth={depth + 1}
                    keyPrefix={itemKey}
                  />
                )}
              </div>
            </div>
          </li>
        );
      })}
    </ListTag>
  );
}

function alignmentClass(align: TableAlignment | undefined): string {
  if (align === "center") return "text-center";
  if (align === "right") return "text-right";
  return "text-left";
}

export function MarkdownRenderer({ content }: { content: string }) {
  const blocks = parseMarkdownBlocks(content);

  return (
    <div className="space-y-2">
      {blocks.map((block, idx) => {
        const key = `blk-${idx}`;
        switch (block.type) {
          case "code":
            return (
              <CodeBlock key={key} language={block.language} code={block.code} />
            );
          case "heading": {
            const headingClasses: Record<1 | 2 | 3 | 4, string> = {
              1: "mt-4 first:mt-0 mb-1.5 text-[18px] font-semibold tracking-tight text-[var(--text-strong)]",
              2: "mt-4 first:mt-0 mb-1.5 text-[16.5px] font-semibold text-[var(--text-strong)]",
              3: "mt-3.5 first:mt-0 mb-1 text-[15px] font-semibold text-[var(--text-strong)]",
              4: "mt-3 first:mt-0 mb-1 text-[14px] font-semibold text-[var(--text-primary)]",
            };
            const Tag = `h${block.level}` as "h1" | "h2" | "h3" | "h4";
            return (
              <Tag key={key} className={headingClasses[block.level]}>
                {renderInlineMarkdown(block.text)}
              </Tag>
            );
          }
          case "hr":
            return <hr key={key} className="my-3.5 border-[var(--border-divider)]" />;
          case "blockquote":
            return (
              <blockquote
                key={key}
                className="my-2.5 rounded-r-lg border-l-2 border-[var(--border-hover)] bg-[var(--bg-surface)]/60 px-3.5 py-2 text-[13px] leading-relaxed text-[var(--text-body)]"
              >
                {block.lines.map((line, lIdx) => (
                  <p key={`${key}-q-${lIdx}`} className={lIdx > 0 ? "mt-1" : ""}>
                    {renderInlineMarkdown(line)}
                  </p>
                ))}
              </blockquote>
            );
          case "table":
            return (
              <div
                key={key}
                className="my-3 w-full overflow-x-auto rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]"
              >
                <table className="w-full min-w-[420px] border-collapse text-[13px]">
                  <thead>
                    <tr className="border-b border-[var(--border-default)] bg-[var(--bg-surface)]">
                      {block.headers.map((header, hIdx) => (
                        <th
                          key={`${key}-th-${hIdx}`}
                          className={`px-3.5 py-2 font-semibold text-[var(--text-primary)] ${alignmentClass(
                            block.alignments[hIdx]
                          )}`}
                        >
                          {renderInlineMarkdown(header)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-divider)]">
                    {block.rows.map((row, rIdx) => (
                      <tr
                        key={`${key}-tr-${rIdx}`}
                        className="transition-colors hover:bg-[var(--bg-surface)]/45"
                      >
                        {row.map((cell, cIdx) => (
                          <td
                            key={`${key}-td-${rIdx}-${cIdx}`}
                            className={`px-3.5 py-2 align-top leading-relaxed text-[var(--text-secondary)] ${alignmentClass(
                              block.alignments[cIdx]
                            )}`}
                          >
                            {renderInlineMarkdown(cell)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          case "list":
            return (
              <ListItemsView
                key={key}
                items={block.items}
                ordered={block.ordered}
                keyPrefix={key}
              />
            );
          case "paragraph":
          default:
            return (
              <p
                key={key}
                className="my-1.5 text-[13.5px] leading-relaxed text-[var(--text-secondary)]"
              >
                {renderInlineMarkdown(block.text)}
              </p>
            );
        }
      })}
    </div>
  );
}

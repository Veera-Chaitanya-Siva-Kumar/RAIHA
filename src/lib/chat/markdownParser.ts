export type InlineToken =
  | { type: "text"; value: string }
  | { type: "code"; value: string }
  | { type: "bold"; children: InlineToken[] }
  | { type: "italic"; children: InlineToken[] }
  | { type: "bold_italic"; children: InlineToken[] }
  | { type: "link"; label: string; href: string | null }
  | { type: "citation"; label: string };

export type TableAlignment = "left" | "center" | "right";

export interface MarkdownListItem {
  ordered: boolean;
  markerNumber?: number;
  text: string;
  children: MarkdownListItem[];
}

export type MarkdownBlock =
  | { type: "heading"; level: 1 | 2 | 3 | 4; text: string }
  | { type: "code"; language: string; code: string }
  | { type: "hr" }
  | { type: "blockquote"; lines: string[] }
  | {
      type: "table";
      headers: string[];
      alignments: TableAlignment[];
      rows: string[][];
    }
  | { type: "list"; ordered: boolean; startNumber: number; items: MarkdownListItem[] }
  | { type: "paragraph"; text: string };

const SAFE_URL_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);

/**
 * Validate and normalize Markdown link URLs.
 * Rejects javascript:, vbscript:, data:, file:, blob:, and protocol-relative // URLs.
 */
export function sanitizeMarkdownUrl(rawUrl: string): string | null {
  const cleaned = rawUrl.replace(/[\u0000-\u001F\u007F\s]+/g, "").trim();
  if (!cleaned) return null;

  if (cleaned.startsWith("#")) {
    return /^#[A-Za-z0-9_-][A-Za-z0-9_.:-]*$/.test(cleaned) ? cleaned : null;
  }

  if (cleaned.startsWith("//")) {
    return null;
  }

  try {
    const parsed = new URL(cleaned);
    if (!SAFE_URL_PROTOCOLS.has(parsed.protocol.toLowerCase())) {
      return null;
    }
    return parsed.toString();
  } catch {
    return null;
  }
}

function unescapeBackslash(text: string): string {
  return text.replace(/\\([\\`*_{}[\]()#+\-.!|])/g, "$1");
}

function splitTableRow(line: string): string[] {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|") && !trimmed.endsWith("\\|")) {
    trimmed = trimmed.slice(0, -1);
  }

  const cells: string[] = [];
  let current = "";
  for (let i = 0; i < trimmed.length; i++) {
    const ch = trimmed[i];
    if (ch === "\\" && i + 1 < trimmed.length && trimmed[i + 1] === "|") {
      current += "|";
      i++;
      continue;
    }
    if (ch === "|") {
      cells.push(current.trim());
      current = "";
      continue;
    }
    current += ch;
  }
  cells.push(current.trim());
  return cells;
}

function parseTableSeparatorRow(line: string): TableAlignment[] | null {
  if (!line.includes("|") && !/^\s*:?-{3,}:?\s*$/.test(line)) {
    return null;
  }
  const trimmed = line.trim();
  if (!trimmed.includes("-")) return null;

  const parts = splitTableRow(trimmed);
  if (parts.length === 0) return null;

  const alignments: TableAlignment[] = [];
  for (const part of parts) {
    const cell = part.trim();
    if (!/^:?-{3,}:?$/.test(cell)) {
      return null;
    }
    if (cell.startsWith(":") && cell.endsWith(":")) {
      alignments.push("center");
    } else if (cell.endsWith(":")) {
      alignments.push("right");
    } else {
      alignments.push("left");
    }
  }
  return alignments;
}

const HEADING_RE = /^(#{1,4})\s+(.+?)\s*#*$/;
const FENCE_RE = /^(\s*)(```|~~~)(.*)$/;
const HR_RE = /^\s*(?:---|\*\*\*|___)\s*$/;
const BLOCKQUOTE_RE = /^\s*>\s?(.*)$/;
const BULLET_RE = /^([ \t]*)[-*+]\s+(.*)$/;
const ORDERED_RE = /^([ \t]*)(\d+)[.)]\s+(.*)$/;

function matchListLine(
  line: string
): { indent: number; ordered: boolean; markerNumber?: number; text: string } | null {
  const ordered = ORDERED_RE.exec(line);
  if (ordered) {
    const rawIndent = ordered[1].replace(/\t/g, "  ").length;
    return {
      indent: rawIndent,
      ordered: true,
      markerNumber: Number(ordered[2]),
      text: ordered[3],
    };
  }
  const bullet = BULLET_RE.exec(line);
  if (bullet) {
    const rawIndent = bullet[1].replace(/\t/g, "  ").length;
    return {
      indent: rawIndent,
      ordered: false,
      text: bullet[2],
    };
  }
  return null;
}

function isBlockStart(lines: string[], index: number): boolean {
  const line = lines[index];
  if (line.trim() === "") return true;
  if (FENCE_RE.test(line)) return true;
  if (HEADING_RE.test(line.trim())) return true;
  if (HR_RE.test(line)) return true;
  if (BLOCKQUOTE_RE.test(line)) return true;
  if (matchListLine(line) !== null) return true;
  if (
    index + 1 < lines.length &&
    line.includes("|") &&
    parseTableSeparatorRow(lines[index + 1]) !== null
  ) {
    return true;
  }
  return false;
}

/**
 * Parse Markdown text into deterministic, React-safe block AST nodes.
 * Raw HTML tags are never interpreted as DOM nodes; they remain plain escaped text.
 */
export function parseMarkdownBlocks(content: string): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = [];
  const lines = content.replace(/\r\n?/g, "\n").split("\n");
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (line.trim() === "") {
      i++;
      continue;
    }

    // 1. Fenced code blocks
    const fenceMatch = FENCE_RE.exec(line);
    if (fenceMatch) {
      const fenceToken = fenceMatch[2];
      const language = fenceMatch[3].trim();
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trimStart().startsWith(fenceToken)) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) {
        i++; // consume closing fence
      }
      blocks.push({
        type: "code",
        language,
        code: codeLines.join("\n"),
      });
      continue;
    }

    // 2. Headings (# to ####)
    const headingMatch = HEADING_RE.exec(line.trim());
    if (headingMatch) {
      const level = Math.min(4, headingMatch[1].length) as 1 | 2 | 3 | 4;
      blocks.push({
        type: "heading",
        level,
        text: headingMatch[2].trim(),
      });
      i++;
      continue;
    }

    // 3. Horizontal rule
    if (HR_RE.test(line)) {
      blocks.push({ type: "hr" });
      i++;
      continue;
    }

    // 4. Blockquote
    if (BLOCKQUOTE_RE.test(line)) {
      const quoteLines: string[] = [];
      while (i < lines.length) {
        const qm = BLOCKQUOTE_RE.exec(lines[i]);
        if (!qm) break;
        quoteLines.push(qm[1]);
        i++;
      }
      blocks.push({ type: "blockquote", lines: quoteLines });
      continue;
    }

    // 5. Markdown Tables
    if (i + 1 < lines.length && line.includes("|")) {
      const alignments = parseTableSeparatorRow(lines[i + 1]);
      if (alignments !== null) {
        const headers = splitTableRow(line);
        const colCount = Math.max(headers.length, alignments.length);
        const normalizedAlignments: TableAlignment[] = Array.from(
          { length: colCount },
          (_, idx) => alignments[idx] ?? "left"
        );
        const normalizedHeaders = Array.from(
          { length: colCount },
          (_, idx) => headers[idx] ?? ""
        );
        const rows: string[][] = [];
        i += 2;
        while (i < lines.length) {
          const rowLine = lines[i];
          if (rowLine.trim() === "" || !rowLine.includes("|")) break;
          if (HEADING_RE.test(rowLine.trim()) || FENCE_RE.test(rowLine)) break;
          const cells = splitTableRow(rowLine);
          rows.push(
            Array.from({ length: colCount }, (_, idx) => cells[idx] ?? "")
          );
          i++;
        }
        blocks.push({
          type: "table",
          headers: normalizedHeaders,
          alignments: normalizedAlignments,
          rows,
        });
        continue;
      }
    }

    // 6. Ordered and Bullet Lists (with nested children)
    const firstList = matchListLine(line);
    if (firstList !== null) {
      const topOrdered = firstList.ordered;
      const startNumber = firstList.markerNumber ?? 1;
      const rootItems: MarkdownListItem[] = [];
      const stack: Array<{ indent: number; item: MarkdownListItem }> = [];

      while (i < lines.length) {
        const curLine = lines[i];
        if (curLine.trim() === "") {
          // Allow single blank line spacing between items of the same top-level list type
          const next = i + 1 < lines.length ? matchListLine(lines[i + 1]) : null;
          if (next && next.indent === firstList.indent && next.ordered === topOrdered) {
            i++;
            continue;
          }
          break;
        }

        const matched = matchListLine(curLine);
        if (!matched) {
          // Soft continuation line belonging to the current list item
          if (stack.length > 0 && !isBlockStart(lines, i)) {
            stack[stack.length - 1].item.text =
              `${stack[stack.length - 1].item.text} ${curLine.trim()}`;
            i++;
            continue;
          }
          break;
        }

        // Top-level switch between ordered <-> unordered starts a separate list block
        if (
          matched.indent <= firstList.indent &&
          matched.ordered !== topOrdered &&
          rootItems.length > 0
        ) {
          break;
        }

        const node: MarkdownListItem = {
          ordered: matched.ordered,
          markerNumber: matched.markerNumber,
          text: matched.text,
          children: [],
        };

        while (stack.length > 0 && matched.indent <= stack[stack.length - 1].indent) {
          stack.pop();
        }

        if (stack.length === 0) {
          rootItems.push(node);
        } else {
          stack[stack.length - 1].item.children.push(node);
        }
        stack.push({ indent: matched.indent, item: node });
        i++;
      }

      blocks.push({
        type: "list",
        ordered: topOrdered,
        startNumber,
        items: rootItems,
      });
      continue;
    }

    // 7. Paragraphs
    const paraLines: string[] = [];
    while (i < lines.length && !isBlockStart(lines, i)) {
      paraLines.push(lines[i].trim());
      i++;
    }
    if (paraLines.length > 0) {
      blocks.push({
        type: "paragraph",
        text: paraLines.join(" "),
      });
    } else {
      blocks.push({
        type: "paragraph",
        text: line.trim(),
      });
      i++;
    }
  }

  return blocks;
}

/**
 * Tokenize inline Markdown formatting, links, code spans, and [C1] citations safely.
 */
export function parseInlineTokens(text: string): InlineToken[] {
  const tokens: InlineToken[] = [];
  // Order of precedence: inline code, markdown link (allowing one level of balanced parens), [C1] citation, ***bold italic***, **bold**, *italic*
  const pattern =
    /`([^`\n]+)`|\[([^\]\n]+)\]\(([^()\n]*(?:\([^()\n]*\)[^()\n]*)*)\)|\[(C\d+(?:\s*,\s*C\d+)*)\](?!\()|\*\*\*((?!\s)(?:[^*\n]|\*(?!\*\*))+?(?<!\s))\*\*\*|\*\*((?!\s)(?:[^*\n]|\*(?!\*))+?(?<!\s))\*\*|\*((?!\s)[^*\n]+?(?<!\s))\*/gi;

  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      tokens.push({
        type: "text",
        value: unescapeBackslash(text.slice(lastIndex, match.index)),
      });
    }

    if (match[1] !== undefined) {
      tokens.push({ type: "code", value: match[1] });
    } else if (match[2] !== undefined && match[3] !== undefined) {
      const rawUrl = match[3].replace(/\s+"[^"]*"\s*$/, "").trim();
      tokens.push({
        type: "link",
        label: unescapeBackslash(match[2]),
        href: sanitizeMarkdownUrl(rawUrl),
      });
    } else if (match[4] !== undefined) {
      const normalized = match[4]
        .split(",")
        .map((s) => s.trim().toUpperCase())
        .join(", ");
      tokens.push({ type: "citation", label: `[${normalized}]` });
    } else if (match[5] !== undefined) {
      tokens.push({
        type: "bold_italic",
        children: parseInlineTokens(match[5]),
      });
    } else if (match[6] !== undefined) {
      tokens.push({
        type: "bold",
        children: parseInlineTokens(match[6]),
      });
    } else if (match[7] !== undefined) {
      tokens.push({
        type: "italic",
        children: parseInlineTokens(match[7]),
      });
    }

    lastIndex = pattern.lastIndex;
  }

  if (lastIndex < text.length) {
    tokens.push({
      type: "text",
      value: unescapeBackslash(text.slice(lastIndex)),
    });
  }

  return tokens;
}

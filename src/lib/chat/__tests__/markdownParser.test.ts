import assert from "node:assert/strict";
import test from "node:test";
import {
  parseInlineTokens,
  parseMarkdownBlocks,
  sanitizeMarkdownUrl,
} from "../markdownParser";

test("parseMarkdownBlocks parses multiple headings and nested bullet/ordered lists", () => {
  const md = [
    "## Overview",
    "",
    "### Key Responsibilities",
    "",
    "- **PostgreSQL**:",
    "  - Stores chunks and jobs [C1]",
    "- **Qdrant**:",
    "  - Stores embeddings [C2]",
    "",
    "### Process Steps",
    "",
    "1. Upload PDF document [C1]",
    "",
    "2. Run worker indexing [C2]",
    "  - Update embedding status",
  ].join("\n");

  const blocks = parseMarkdownBlocks(md);
  assert.equal(blocks[0]?.type, "heading");
  if (blocks[0]?.type === "heading") {
    assert.equal(blocks[0].level, 2);
    assert.equal(blocks[0].text, "Overview");
  }

  assert.equal(blocks[1]?.type, "heading");
  if (blocks[1]?.type === "heading") {
    assert.equal(blocks[1].level, 3);
    assert.equal(blocks[1].text, "Key Responsibilities");
  }

  assert.equal(blocks[2]?.type, "list");
  if (blocks[2]?.type === "list") {
    assert.equal(blocks[2].ordered, false);
    assert.equal(blocks[2].items.length, 2);
    assert.equal(blocks[2].items[0].children.length, 1);
    assert.equal(blocks[2].items[0].children[0].text, "Stores chunks and jobs [C1]");
  }

  assert.equal(blocks[4]?.type, "list");
  if (blocks[4]?.type === "list") {
    assert.equal(blocks[4].ordered, true);
    assert.equal(blocks[4].items.length, 2);
    assert.equal(blocks[4].items[0].markerNumber, 1);
    assert.equal(blocks[4].items[1].markerNumber, 2);
    assert.equal(blocks[4].items[1].children.length, 1);
    assert.equal(blocks[4].items[1].children[0].ordered, false);
  }
});

test("parseMarkdownBlocks parses comparison tables with alignment and rows", () => {
  const md = [
    "| Layer | Purpose | Status |",
    "| :--- | :---: | ---: |",
    "| PostgreSQL | Chunk truth [C1] | Active |",
    "| Qdrant | Vector search [C2] | Indexed |",
  ].join("\n");

  const blocks = parseMarkdownBlocks(md);
  assert.equal(blocks.length, 1);
  assert.equal(blocks[0]?.type, "table");
  if (blocks[0]?.type === "table") {
    assert.deepEqual(blocks[0].headers, ["Layer", "Purpose", "Status"]);
    assert.deepEqual(blocks[0].alignments, ["left", "center", "right"]);
    assert.equal(blocks[0].rows.length, 2);
    assert.deepEqual(blocks[0].rows[0], ["PostgreSQL", "Chunk truth [C1]", "Active"]);
  }
});

test("parseMarkdownBlocks parses fenced code blocks, blockquotes, and horizontal rules", () => {
  const md = [
    "> Grounded evidence boundary.",
    "",
    "---",
    "",
    "```python",
    "def check():",
    "    return 42",
    "```",
  ].join("\n");

  const blocks = parseMarkdownBlocks(md);
  assert.equal(blocks[0]?.type, "blockquote");
  assert.equal(blocks[1]?.type, "hr");
  assert.equal(blocks[2]?.type, "code");
  if (blocks[2]?.type === "code") {
    assert.equal(blocks[2].language, "python");
    assert.equal(blocks[2].code, "def check():\n    return 42");
  }
});

test("parseInlineTokens handles bold, italic, code, citations, links, and keeps raw HTML inert", () => {
  const line =
    "Use **bold**, *emphasis*, `inline_var`, [C1, C2], [Docs](https://example.com/spec), <script>alert(1)</script>";
  const tokens = parseInlineTokens(line);

  assert.ok(tokens.some((t) => t.type === "bold"));
  assert.ok(tokens.some((t) => t.type === "italic"));
  assert.ok(tokens.some((t) => t.type === "code" && t.value === "inline_var"));
  assert.ok(tokens.some((t) => t.type === "citation" && t.label === "[C1, C2]"));
  assert.ok(
    tokens.some(
      (t) =>
        t.type === "link" &&
        t.label === "Docs" &&
        t.href === "https://example.com/spec"
    )
  );
  // Raw HTML stays literal escaped text token, never an executable element
  assert.ok(
    tokens.some(
      (t) => t.type === "text" && t.value.includes("<script>alert(1)</script>")
    )
  );
});

test("sanitizeMarkdownUrl blocks javascript, vbscript, data, and protocol-relative links", () => {
  assert.equal(sanitizeMarkdownUrl("https://raiha.ai/docs"), "https://raiha.ai/docs");
  assert.equal(sanitizeMarkdownUrl("http://localhost:3000"), "http://localhost:3000/");
  assert.equal(sanitizeMarkdownUrl("mailto:sec@raiha.ai"), "mailto:sec@raiha.ai");
  assert.equal(sanitizeMarkdownUrl("#section-1"), "#section-1");

  assert.equal(sanitizeMarkdownUrl("javascript:alert(1)"), null);
  assert.equal(sanitizeMarkdownUrl("  java\tscript:alert(1)"), null);
  assert.equal(sanitizeMarkdownUrl("vbscript:msgbox(1)"), null);
  assert.equal(sanitizeMarkdownUrl("data:text/html,<script>alert(1)</script>"), null);
  assert.equal(sanitizeMarkdownUrl("//evil.example/payload"), null);

  const tokens = parseInlineTokens("[Click me](javascript:alert(1))");
  assert.deepEqual(tokens, [
    { type: "link", label: "Click me", href: null },
  ]);

  const wikiTokens = parseInlineTokens("[MD](https://en.wikipedia.org/wiki/Markdown_(markup))");
  assert.deepEqual(wikiTokens, [
    {
      type: "link",
      label: "MD",
      href: "https://en.wikipedia.org/wiki/Markdown_(markup)",
    },
  ]);
});

/**
 * A small, pure markdown parser for AI answers: produces a block/inline AST that `Markdown.tsx` renders with plain
 * React elements. No HTML is ever produced or passed through: raw `<tags>` stay literal text, links keep only their
 * text (nothing is fetched or linked).
 *
 * Blocks: headings h1–h4 (deeper levels clamp to 4), paragraphs, ul/ol with one nesting level, fenced code,
 * GFM tables, hr, blockquote. Inlines: bold, italic, inline code.
 */

export type Inline =
  | { type: "text"; text: string }
  | { type: "strong"; children: Inline[] }
  | { type: "em"; children: Inline[] }
  | { type: "code"; text: string };

export type Align = "left" | "center" | "right" | null;

export interface ListItem {
  children: Inline[];
  sublist: ListBlock | null;
}

export interface ListBlock {
  type: "list";
  ordered: boolean;
  start: number;
  items: ListItem[];
}

export type Block =
  | { type: "heading"; level: 1 | 2 | 3 | 4; children: Inline[] }
  | { type: "paragraph"; children: Inline[] }
  | ListBlock
  | { type: "code"; lang: string; text: string }
  | { type: "table"; align: Align[]; head: Inline[][]; rows: Inline[][][] }
  | { type: "hr" }
  | { type: "blockquote"; children: Block[] };

// --- block level ---------------------------------------------------------------------

const FENCE = /^ {0,3}(`{3,}|~{3,})\s*([^`\s]*)/;
const HEADING = /^ {0,3}(#{1,6})(?:\s+(.*?))?\s*$/;
const HR = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
const QUOTE = /^ {0,3}> ?(.*)$/;
const LIST_ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const TABLE_SEP = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

const indentOf = (s: string) => s.replace(/\t/g, "    ").match(/^ */)![0].length;
const isTableStart = (lines: string[], i: number) =>
  lines[i].includes("|") && i + 1 < lines.length && lines[i + 1].includes("-") && TABLE_SEP.test(lines[i + 1]);

/** True when a line begins a block other than a paragraph (so it interrupts a paragraph or list item). */
function startsBlock(lines: string[], i: number): boolean {
  const l = lines[i];
  return FENCE.test(l) || HEADING.test(l) || HR.test(l) || QUOTE.test(l) || LIST_ITEM.test(l) || isTableStart(lines, i);
}

function splitRow(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
  const cells: string[] = [];
  let cur = "";
  let inCode = false;
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (c === "\\" && s[i + 1] === "|") { cur += "|"; i++; continue; }
    if (c === "`") inCode = !inCode;
    if (c === "|" && !inCode) { cells.push(cur.trim()); cur = ""; continue; }
    cur += c;
  }
  cells.push(cur.trim());
  return cells;
}

function parseAlign(cell: string): Align {
  const l = cell.startsWith(":");
  const r = cell.endsWith(":");
  return l && r ? "center" : r ? "right" : l ? "left" : null;
}

function parseList(lines: string[], start: number): { block: ListBlock; next: number } {
  const first = lines[start].match(LIST_ITEM)!;
  const base = indentOf(first[1]);
  const ordered = /\d/.test(first[2]);
  const block: ListBlock = { type: "list", ordered, start: ordered ? parseInt(first[2], 10) : 1, items: [] };
  // Raw text per item, parsed into inlines at the end (continuation lines join with a space).
  const texts: string[] = [];
  const subTexts: string[][] = [];
  let i = start;

  while (i < lines.length) {
    const line = lines[i];
    const m = line.match(LIST_ITEM);
    if (line.trim() === "") {
      // A blank line ends the list unless another item of this list (or a nested one) follows.
      let j = i + 1;
      while (j < lines.length && lines[j].trim() === "") j++;
      const nm = j < lines.length ? lines[j].match(LIST_ITEM) : null;
      if (nm && (indentOf(nm[1]) > base || /\d/.test(nm[2]) === ordered)) { i = j; continue; }
      break;
    }
    if (m && indentOf(m[1]) <= base) {
      if (/\d/.test(m[2]) !== ordered) break; // a different list type starts a new list
      block.items.push({ children: [], sublist: null });
      texts.push(m[3]);
      subTexts.push([]);
      i++;
      continue;
    }
    if (m) {
      // Nested item: everything deeper than the base level belongs to one sublist (one nesting level).
      const item = block.items[block.items.length - 1];
      if (!item.sublist) {
        const sub = /\d/.test(m[2]);
        item.sublist = { type: "list", ordered: sub, start: sub ? parseInt(m[2], 10) : 1, items: [] };
      }
      item.sublist.items.push({ children: [], sublist: null });
      subTexts[subTexts.length - 1].push(m[3]);
      i++;
      continue;
    }
    if (indentOf(line) <= base && startsBlock(lines, i)) break;
    // Continuation of the last (sub)item.
    const subs = subTexts[subTexts.length - 1];
    if (subs.length > 0 && indentOf(line) > base) subs[subs.length - 1] += " " + line.trim();
    else texts[texts.length - 1] += " " + line.trim();
    i++;
  }

  block.items.forEach((item, k) => {
    item.children = parseInline(texts[k]);
    item.sublist?.items.forEach((s, n) => { s.children = parseInline(subTexts[k][n]); });
  });
  return { block, next: i };
}

export function parseMarkdown(src: string): Block[] {
  const lines = src.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (line.trim() === "") { i++; continue; }

    const fence = line.match(FENCE);
    if (fence) {
      const marker = fence[1];
      const body: string[] = [];
      i++;
      while (i < lines.length && !(lines[i].trim().startsWith(marker) && lines[i].trim().replace(/[`~]/g, "") === "")) {
        body.push(lines[i]);
        i++;
      }
      i++; // closing fence (or past the end)
      blocks.push({ type: "code", lang: fence[2], text: body.join("\n") });
      continue;
    }

    const h = line.match(HEADING);
    if (h) {
      const level = Math.min(h[1].length, 4) as 1 | 2 | 3 | 4;
      blocks.push({ type: "heading", level, children: parseInline((h[2] ?? "").replace(/\s+#+$/, "")) });
      i++;
      continue;
    }

    if (HR.test(line)) { blocks.push({ type: "hr" }); i++; continue; }

    if (QUOTE.test(line)) {
      const inner: string[] = [];
      while (i < lines.length && lines[i].trim() !== "") {
        const q = lines[i].match(QUOTE);
        inner.push(q ? q[1] : lines[i]); // lazy continuation lines belong to the quote
        i++;
      }
      blocks.push({ type: "blockquote", children: parseMarkdown(inner.join("\n")) });
      continue;
    }

    if (isTableStart(lines, i)) {
      const head = splitRow(line);
      const align = splitRow(lines[i + 1]).map(parseAlign);
      const rows: Inline[][][] = [];
      i += 2;
      while (i < lines.length && lines[i].trim() !== "" && lines[i].includes("|")) {
        const cells = splitRow(lines[i]);
        rows.push(head.map((_, c) => parseInline(cells[c] ?? "")));
        i++;
      }
      blocks.push({ type: "table", align: head.map((_, c) => align[c] ?? null), head: head.map(parseInline), rows });
      continue;
    }

    if (LIST_ITEM.test(line)) {
      const { block, next } = parseList(lines, i);
      blocks.push(block);
      i = next;
      continue;
    }

    const para: string[] = [line.trim()];
    i++;
    while (i < lines.length && lines[i].trim() !== "" && !startsBlock(lines, i)) {
      para.push(lines[i].trim());
      i++;
    }
    blocks.push({ type: "paragraph", children: parseInline(para.join(" ")) });
  }
  return blocks;
}

// --- inline level --------------------------------------------------------------------

const ESCAPABLE = "\\`*_{}[]()#+-.!|<>~";
const LINK = /^!?\[([^\]]*)\]\(\s*<?[^)\s>]*>?(?:\s+"[^"]*")?\s*\)/;
const AUTOLINK = /^<((?:https?|mailto):[^>\s]+)>/;
const isWord = (c: string | undefined) => c !== undefined && /[\p{L}\p{N}]/u.test(c);
const isSpace = (c: string | undefined) => c === undefined || /\s/.test(c);

/** Index of the closing delimiter for an emphasis run opened at `from`, or -1. */
function findClose(s: string, from: number, delim: string): number {
  const ch = delim[0];
  for (let j = from; j <= s.length - delim.length; j++) {
    if (s[j] === "\\") { j++; continue; }
    if (s[j] === "`") { // skip over inline code spans
      const end = s.indexOf("`", j + 1);
      if (end > 0) { j = end; continue; }
    }
    if (s.startsWith(delim, j) && !isSpace(s[j - 1]) && s[j + delim.length] !== ch) {
      if (delim.length === 1 && s[j - 1] === ch) continue; // part of a longer run
      if (ch === "_" && isWord(s[j + delim.length])) continue; // snake_case is not emphasis
      return j;
    }
  }
  return -1;
}

export function parseInline(s: string): Inline[] {
  const out: Inline[] = [];
  let text = "";
  const flush = () => { if (text) { out.push({ type: "text", text }); text = ""; } };
  let i = 0;

  while (i < s.length) {
    const c = s[i];

    if (c === "\\" && i + 1 < s.length && ESCAPABLE.includes(s[i + 1])) { text += s[i + 1]; i += 2; continue; }

    if (c === "`") {
      const run = s.slice(i).match(/^`+/)![0];
      const end = s.indexOf(run, i + run.length);
      if (end > 0) {
        flush();
        let code = s.slice(i + run.length, end);
        if (code.startsWith(" ") && code.endsWith(" ") && code.trim()) code = code.slice(1, -1);
        out.push({ type: "code", text: code });
        i = end + run.length;
        continue;
      }
      text += run;
      i += run.length;
      continue;
    }

    if (c === "[" || (c === "!" && s[i + 1] === "[")) {
      const m = s.slice(i).match(LINK);
      if (m) { // links and images keep only their text
        flush();
        out.push(...parseInline(m[1]));
        i += m[0].length;
        continue;
      }
    }

    if (c === "<") {
      const m = s.slice(i).match(AUTOLINK);
      if (m) { text += m[1]; i += m[0].length; continue; }
    }

    if (c === "*" || c === "_") {
      const canOpen = !isSpace(s[i + 1]) && !(c === "_" && isWord(s[i - 1]));
      const double = s[i + 1] === c;
      if (double && !isSpace(s[i + 2]) && !(c === "_" && isWord(s[i - 1]))) {
        const end = findClose(s, i + 2, c + c);
        if (end > i + 2) {
          flush();
          out.push({ type: "strong", children: parseInline(s.slice(i + 2, end)) });
          i = end + 2;
          continue;
        }
      }
      if (canOpen) {
        const end = findClose(s, i + 1, c);
        if (end > i + 1) {
          flush();
          out.push({ type: "em", children: parseInline(s.slice(i + 1, end)) });
          i = end + 1;
          continue;
        }
      }
    }

    text += c;
    i++;
  }
  flush();
  // Merge text nodes made adjacent by link expansion.
  return out.reduce<Inline[]>((acc, n) => {
    const last = acc[acc.length - 1];
    if (n.type === "text" && last?.type === "text") acc[acc.length - 1] = { type: "text", text: last.text + n.text };
    else acc.push(n);
    return acc;
  }, []);
}

/** Plain text of inline nodes (for titles, tests). */
export function inlineText(nodes: Inline[]): string {
  return nodes.map((n) => (n.type === "text" || n.type === "code" ? n.text : inlineText(n.children))).join("");
}

import { describe, expect, it } from "vitest";
import { type Block, type Inline, inlineText, parseInline, parseMarkdown } from "./markdown";

const text = (t: string): Inline => ({ type: "text", text: t });

describe("parseMarkdown blocks", () => {
  it("parses headings h1–h4 and clamps deeper levels", () => {
    const b = parseMarkdown("# One\n## Two\n### Three\n#### Four\n###### Six");
    expect(b).toEqual([
      { type: "heading", level: 1, children: [text("One")] },
      { type: "heading", level: 2, children: [text("Two")] },
      { type: "heading", level: 3, children: [text("Three")] },
      { type: "heading", level: 4, children: [text("Four")] },
      { type: "heading", level: 4, children: [text("Six")] },
    ]);
  });

  it("joins paragraph lines and splits on blank lines", () => {
    const b = parseMarkdown("first line\nsecond line\n\nnext para");
    expect(b).toEqual([
      { type: "paragraph", children: [text("first line second line")] },
      { type: "paragraph", children: [text("next para")] },
    ]);
  });

  it("parses unordered and ordered lists with one nesting level", () => {
    const [ul, ol] = parseMarkdown("- a\n- b\n  - b1\n  - b2\n- c\n  continued\n\n3. x\n4. y");
    expect(ul.type).toBe("list");
    if (ul.type !== "list" || ol.type !== "list") throw new Error("expected lists");
    expect(ul.ordered).toBe(false);
    expect(ul.items.map((i) => inlineText(i.children))).toEqual(["a", "b", "c continued"]);
    expect(ul.items[1].sublist?.items.map((i) => inlineText(i.children))).toEqual(["b1", "b2"]);
    expect(ol).toMatchObject({ ordered: true, start: 3 });
    expect(ol.items.map((i) => inlineText(i.children))).toEqual(["x", "y"]);
  });

  it("parses a GFM table with alignment", () => {
    const [t] = parseMarkdown("| Coin | Share |\n|:-----|------:|\n| BTC | **60%** |\n| ETH | 40% |");
    expect(t.type).toBe("table");
    if (t.type !== "table") throw new Error("expected table");
    expect(t.align).toEqual(["left", "right"]);
    expect(t.head.map(inlineText)).toEqual(["Coin", "Share"]);
    expect(t.rows.map((r) => r.map(inlineText))).toEqual([["BTC", "60%"], ["ETH", "40%"]]);
    expect(t.rows[0][1]).toEqual([{ type: "strong", children: [text("60%")] }]);
  });

  it("keeps fenced code verbatim, markdown inside is not parsed", () => {
    const b = parseMarkdown("```python\n# not a heading\n**x** <b>\n```\nafter");
    expect(b).toEqual<Block[]>([
      { type: "code", lang: "python", text: "# not a heading\n**x** <b>" },
      { type: "paragraph", children: [text("after")] },
    ]);
  });

  it("parses hr and blockquote", () => {
    const b = parseMarkdown("---\n> quoted **bold**\n> more");
    expect(b[0]).toEqual({ type: "hr" });
    expect(b[1]).toEqual({
      type: "blockquote",
      children: [{ type: "paragraph", children: [text("quoted "), { type: "strong", children: [text("bold")] }, text(" more")] }],
    });
  });
});

describe("parseInline", () => {
  it("parses bold, italic and inline code", () => {
    expect(parseInline("a **b** *c* _d_ `e*f`")).toEqual([
      text("a "), { type: "strong", children: [text("b")] }, text(" "), { type: "em", children: [text("c")] },
      text(" "), { type: "em", children: [text("d")] }, text(" "), { type: "code", text: "e*f" },
    ]);
  });

  it("handles bold-italic and leaves snake_case and lone stars alone", () => {
    expect(parseInline("***x***")).toEqual([{ type: "strong", children: [{ type: "em", children: [text("x")] }] }]);
    expect(parseInline("my_var_name and 2 * 3 * 4")).toEqual([text("my_var_name and 2 * 3 * 4")]);
  });

  it("turns links and images into plain text", () => {
    expect(parseInline("see [the **docs**](https://evil.example/x \"t\") and ![alt](http://img/x.png)")).toEqual([
      text("see the "), { type: "strong", children: [text("docs")] }, text(" and alt"),
    ]);
    const all = JSON.stringify(parseMarkdown("[click](javascript:alert(1)) <https://example.com>"));
    expect(all).not.toContain("javascript:");
    expect(all).not.toContain("href");
  });
});

describe("HTML is never interpreted", () => {
  it("keeps <script> and <img onerror> as literal text nodes", () => {
    const b = parseMarkdown("<script>alert(1)</script>\n\nhi <img src=x onerror=alert(1)> there");
    expect(b).toEqual([
      { type: "paragraph", children: [text("<script>alert(1)</script>")] },
      { type: "paragraph", children: [text("hi <img src=x onerror=alert(1)> there")] },
    ]);
  });

  it("keeps HTML inside headings, list items and table cells as text", () => {
    const b = parseMarkdown("# <b>x</b>\n\n- <iframe src=y>\n\n| <i>a</i> |\n|---|\n| <svg onload=z> |");
    expect(JSON.stringify(b)).not.toMatch(/"type":"(?!heading|text|list|table)/);
    const [h, l, t] = b;
    if (h.type !== "heading" || l.type !== "list" || t.type !== "table") throw new Error("shape");
    expect(h.children).toEqual([text("<b>x</b>")]);
    expect(l.items[0].children).toEqual([text("<iframe src=y>")]);
    expect(t.rows[0][0]).toEqual([text("<svg onload=z>")]);
  });
});

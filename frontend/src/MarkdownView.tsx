/** Renders the `markdown.ts` AST with plain React elements: all text goes through React escaping, no raw HTML.
 *  (Not `Markdown.tsx`: on case-insensitive file systems `./Markdown` would resolve to `markdown.ts`.) */
import { useMemo } from "react";
import { type Block, type Inline, type ListBlock, parseMarkdown } from "./markdown";

function Inlines({ nodes }: { nodes: Inline[] }) {
  return (
    <>
      {nodes.map((n, i) => {
        switch (n.type) {
          case "text": return n.text;
          case "code": return <code key={i}>{n.text}</code>;
          case "strong": return <strong key={i}><Inlines nodes={n.children} /></strong>;
          case "em": return <em key={i}><Inlines nodes={n.children} /></em>;
        }
      })}
    </>
  );
}

function List({ list }: { list: ListBlock }) {
  const items = list.items.map((it, i) => (
    <li key={i}>
      <Inlines nodes={it.children} />
      {it.sublist && <List list={it.sublist} />}
    </li>
  ));
  return list.ordered ? <ol start={list.start !== 1 ? list.start : undefined}>{items}</ol> : <ul>{items}</ul>;
}

// Answer headings sit inside a card under the page's h1/h2, so md h1..h4 render as h3..h6.
const HEADING_TAG = { 1: "h3", 2: "h4", 3: "h5", 4: "h6" } as const;

function Blocks({ blocks }: { blocks: Block[] }) {
  return (
    <>
      {blocks.map((b, i) => {
        switch (b.type) {
          case "heading": {
            const Tag = HEADING_TAG[b.level];
            return <Tag key={i} className={`md-h${b.level}`}><Inlines nodes={b.children} /></Tag>;
          }
          case "paragraph": return <p key={i}><Inlines nodes={b.children} /></p>;
          case "list": return <List key={i} list={b} />;
          case "code":
            return <pre key={i} data-lang={b.lang || undefined}><code>{b.text}</code></pre>;
          case "hr": return <hr key={i} />;
          case "blockquote": return <blockquote key={i}><Blocks blocks={b.children} /></blockquote>;
          case "table":
            return (
              <div key={i} className="md-table">
                <table>
                  <thead>
                    <tr>{b.head.map((c, k) => <th key={k} style={{ textAlign: b.align[k] ?? "left" }}><Inlines nodes={c} /></th>)}</tr>
                  </thead>
                  <tbody>
                    {b.rows.map((r, n) => (
                      <tr key={n}>{r.map((c, k) => <td key={k} style={{ textAlign: b.align[k] ?? "left" }}><Inlines nodes={c} /></td>)}</tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
        }
      })}
    </>
  );
}

export default function MarkdownView({ source }: { source: string }) {
  const blocks = useMemo(() => parseMarkdown(source), [source]);
  return <div className="md"><Blocks blocks={blocks} /></div>;
}

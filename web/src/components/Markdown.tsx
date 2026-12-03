// A message for a human to read: markdown (the model's answers) or plain text (your messages), drawn as React nodes
// built from text only. Nothing captured is ever parsed as HTML: a tag in a message stays a tag, as text. Covers what
// answers use: headings, paragraphs, lists (nested by indent), fenced code, quotes, rules, tables, and inline code,
// bold, italic, links. Anything else stays as written.
import type { ReactNode } from "react";

// inline: `code`, **bold**, *italic* or _italic_, [text](target); a web link opens in a new tab, any other target (a
// file of the project) is shown, with the target on hover
const INLINE = /(`+)([^`]+?)\1|\*\*(.+?)\*\*|__(.+?)__|(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])|(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)|\[([^\]]+)\]\(([^)\s]+)\)/g;
function inline(text: string, key = "i"): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0, n = 0;
  for (const m of text.matchAll(INLINE)) {
    const k = `${key}.${n++}`;
    if (m.index! > last) out.push(text.slice(last, m.index));
    if (m[2] != null) out.push(<code key={k} className="md-code">{m[2]}</code>);
    else if (m[3] != null || m[4] != null) out.push(<strong key={k}>{inline(m[3] ?? m[4], k)}</strong>);
    else if (m[5] != null || m[6] != null) out.push(<em key={k}>{inline(m[5] ?? m[6], k)}</em>);
    else if (/^https?:\/\//.test(m[8])) out.push(<a key={k} className="md-link" href={m[8]} target="_blank" rel="noopener" title={m[8]}>{inline(m[7], k)}</a>);
    else out.push(<span key={k} className="md-link" title={m[8]}>{inline(m[7], k)}</span>);
    last = m.index! + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const isTableRow = (line: string) => /^\s*\|.*\|\s*$/.test(line);
const isTableRule = (line: string) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line);
const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map((c) => c.trim());
const isRule = (line: string) => /^\s*([-*_])\s*(\1\s*){2,}$/.test(line);
function startsBlock(lines: string[], i: number) {
  const line = lines[i];
  return /^\s*(```|~~~|#{1,6}\s|>)/.test(line) || LIST.test(line) || isRule(line) || (isTableRow(line) && i + 1 < lines.length && isTableRule(lines[i + 1]));
}

function blocks(text: string, key: string): ReactNode[] {
  const lines = String(text).replace(/\r\n?/g, "\n").split("\n");
  const out: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i], k = `${key}.${i}`;
    if (!line.trim()) { i += 1; continue; }
    const fence = line.match(/^\s*(```+|~~~+)\s*([\w+-]*)/);
    if (fence) {  // code: as written, up to the closing fence
      const body: string[] = [];
      for (i += 1; i < lines.length && !lines[i].trim().startsWith(fence[1]); i += 1) body.push(lines[i]);
      i += 1;
      out.push(<pre key={k} className="md-pre" data-lang={fence[2] || undefined}><code>{body.join("\n")}</code></pre>);
      continue;
    }
    const heading = line.match(/^\s*(#{1,6})\s+(.*?)\s*#*\s*$/);
    if (heading) { out.push(<div key={k} className={`md-h md-h${Math.min(heading[1].length, 4)}`}>{inline(heading[2], k)}</div>); i += 1; continue; }
    if (isRule(line)) { out.push(<hr key={k} className="md-hr" />); i += 1; continue; }
    if (isTableRow(line) && i + 1 < lines.length && isTableRule(lines[i + 1])) {
      const head = cells(line), rows: string[][] = [];
      for (i += 2; i < lines.length && isTableRow(lines[i]); i += 1) rows.push(cells(lines[i]));
      out.push(
        <div key={k} className="md-table-wrap"><table className="md-table"><tbody>
          <tr>{head.map((c, j) => <th key={j}>{inline(c, `${k}h${j}`)}</th>)}</tr>
          {rows.map((r, ri) => <tr key={ri}>{r.map((c, j) => <td key={j}>{inline(c, `${k}r${ri}.${j}`)}</td>)}</tr>)}
        </tbody></table></div>,
      );
      continue;
    }
    if (/^\s*>/.test(line)) {
      const quote: string[] = [];
      for (; i < lines.length && /^\s*>/.test(lines[i]); i += 1) quote.push(lines[i].replace(/^\s*>\s?/, ""));
      out.push(<div key={k} className="md-quote">{blocks(quote.join("\n"), k)}</div>);
      continue;
    }
    if (LIST.test(line)) { const [node, next] = list(lines, i, k); out.push(node); i = next; continue; }
    const para: string[] = [];  // a paragraph: lines up to a blank line or another block; line breaks kept
    for (; i < lines.length && lines[i].trim() && !startsBlock(lines, i); i += 1) para.push(lines[i].trim());
    if (!para.length) { para.push(lines[i].trim()); i += 1; }
    out.push(<p key={k} className="md-p">{para.flatMap((l, n) => [...(n ? [<br key={`b${n}`} />] : []), ...inline(l, `${k}.${n}`)])}</p>);
  }
  return out;
}

/** a list from line i: items at its indent, deeper items nested in the item above, a continuation line joined */
function list(lines: string[], start: number, key: string): [ReactNode, number] {
  const first = lines[start].match(LIST)!, indent = first[1].length, ordered = /\d/.test(first[2]);
  const items: ReactNode[][] = [];
  let i = start;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {  // a blank line ends the list unless an item of it follows
      const m = lines.slice(i + 1).find((l) => l.trim())?.match(LIST);
      if (!m || m[1].length < indent) break;
      i += 1;
      continue;
    }
    const m = line.match(LIST);
    if (m && m[1].length === indent) { items.push(inline(m[3], `${key}.${i}`)); i += 1; }
    else if (m && m[1].length > indent && items.length) { const [node, next] = list(lines, i, `${key}.${i}`); items.at(-1)!.push(node); i = next; }
    else if (!m && items.length && /^\s+\S/.test(line) && !startsBlock(lines, i)) { items.at(-1)!.push(<br key={`b${i}`} />, ...inline(line.trim(), `${key}.${i}`)); i += 1; }
    else break;
  }
  const body = items.map((it, n) => <li key={n}>{it}</li>);
  const node = ordered
    ? <ol key={key} className="md-list" start={parseInt(first[2], 10) !== 1 ? parseInt(first[2], 10) : undefined}>{body}</ol>
    : <ul key={key} className="md-list">{body}</ul>;
  return [node, i];
}

export function Markdown({ text }: { text: string }) {
  return <div className="md">{blocks(text, "m")}</div>;
}

/** plain text: paragraphs on blank lines, line breaks kept, no markup read */
export function Plain({ text }: { text: string }) {
  return (
    <div className="md">
      {String(text).replace(/\r\n?/g, "\n").split(/\n\s*\n/).filter((b) => b.trim()).map((block, k) => (
        <p key={k} className="md-p">{block.split("\n").flatMap((l, n) => [...(n ? [<br key={`b${n}`} />] : []), l])}</p>
      ))}
    </div>
  );
}

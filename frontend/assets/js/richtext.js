/**
 * richtext.js — the little bit of structure an answer can carry.
 *
 * Answers and quotes are plain text, but two shapes matter enough to keep:
 * a pipe table, which must stay a table, and any other multi-line structure
 * (an indented tree, a numbered flow, a labeled list), whose line breaks and
 * indentation are the meaning. Everything is escaped first; nothing here trusts
 * the text it is given.
 */

import { esc } from "./datetime.js";

const isTableRow = (line) => /^\s*\|.*\|\s*$/.test(line);
const isSeparator = (line) => /^\s*\|(?:\s*:?-{2,}:?\s*\|)+\s*$/.test(line);

const cells = (line) => {
  const inner = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return inner.split("|").map((cell) => cell.trim());
};

function renderTable(block) {
  const rows = block.filter((line) => !isSeparator(line)).map(cells);
  if (!rows.length) return "";
  const [header, ...body] = rows;
  const head = header.map((cell) => `<th dir="auto">${esc(cell)}</th>`).join("");
  const bodyRows = body
    .map((row) => `<tr>${row.map((cell) => `<td dir="auto">${esc(cell)}</td>`).join("")}</tr>`)
    .join("");
  return `<table class="mini-table"><thead><tr>${head}</tr></thead><tbody>${bodyRows}</tbody></table>`;
}

/** Plain text to HTML: pipe tables become tables, other blocks keep their lines. */
export function formatText(text) {
  const lines = String(text ?? "").split("\n");
  const blocks = [];
  let index = 0;
  while (index < lines.length) {
    if (isTableRow(lines[index])) {
      const block = [];
      while (index < lines.length && isTableRow(lines[index])) {
        block.push(lines[index]);
        index += 1;
      }
      blocks.push(renderTable(block));
      continue;
    }
    const prose = [];
    while (index < lines.length && !isTableRow(lines[index])) {
      prose.push(lines[index]);
      index += 1;
    }
    const joined = prose.join("\n").replace(/\n{3,}/g, "\n\n").trim();
    if (joined) blocks.push(`<p class="answer__para" dir="auto">${esc(joined)}</p>`);
  }
  return blocks.join("");
}

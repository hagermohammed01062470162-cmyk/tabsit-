/**
 * chart.js — the progress chart: daily accuracy, one line per subject.
 *
 * Hand-drawn inline SVG. No library (the page's Content-Security-Policy allows
 * same-origin scripts only) and no animation. Every colour is a design token,
 * so the chart reads the same in the light and the dark theme: the axes use
 * currentColor with --line and --ink-2, the lines use the theme's own greens,
 * golds and clays, and each line also has its own dash so colour is never the
 * only thing that tells two subjects apart.
 */

import { esc } from "./datetime.js";

const WIDTH = 640;
const HEIGHT = 240;
const PAD = { top: 16, right: 16, bottom: 34, left: 44 };

/** Line colour and dash per series, in order; repeats after the last. */
const STYLES = [
  { stroke: "var(--g800)", dash: "" },
  { stroke: "var(--clay)", dash: "6 4" },
  { stroke: "var(--g500)", dash: "2 3" },
  { stroke: "var(--gold)", dash: "10 4 2 4" },
  { stroke: "var(--ink-3)", dash: "4 4" },
];

const DAY_MS = 24 * 60 * 60 * 1000;
const dayNumber = (iso) => Math.round(Date.parse(`${iso}T00:00:00Z`) / DAY_MS);
const percent = (value) => `${Math.round(value * 100)}%`;

/**
 * The chart as an SVG string.
 * @param {{name: string, points: {date: string, accuracy: number, answered: number, correct: number}[]}[]} series
 */
export function progressChart(series) {
  const drawn = series.filter((item) => item.points.length);
  const days = drawn.flatMap((item) => item.points.map((point) => dayNumber(point.date)));
  const first = Math.min(...days);
  const last = Math.max(...days);
  const span = Math.max(1, last - first);
  const innerW = WIDTH - PAD.left - PAD.right;
  const innerH = HEIGHT - PAD.top - PAD.bottom;
  // One day alone sits in the middle instead of on the left edge.
  const x = (iso) =>
    PAD.left + (last === first ? innerW / 2 : ((dayNumber(iso) - first) / span) * innerW);
  const y = (accuracy) => PAD.top + (1 - accuracy) * innerH;

  const grid = [0, 0.5, 1].map((level) => `
    <line x1="${PAD.left}" x2="${WIDTH - PAD.right}" y1="${y(level)}" y2="${y(level)}" stroke="var(--line)" />
    <text x="${PAD.left - 8}" y="${y(level) + 4}" text-anchor="end" fill="var(--ink-2)" font-size="11">${percent(level)}</text>`).join("");

  const ticks = [...new Set([first, last])].map((day) => {
    const iso = new Date(day * DAY_MS).toISOString().slice(0, 10);
    return `<text x="${x(iso)}" y="${HEIGHT - 10}" text-anchor="middle" fill="var(--ink-2)" font-size="11">${iso}</text>`;
  }).join("");

  const lines = drawn.map((item, position) => {
    const style = STYLES[position % STYLES.length];
    const path = item.points.map((point) => `${x(point.date).toFixed(1)},${y(point.accuracy).toFixed(1)}`).join(" ");
    const dots = item.points.map((point) => `
      <circle cx="${x(point.date).toFixed(1)}" cy="${y(point.accuracy).toFixed(1)}" r="3.5" fill="${style.stroke}">
        <title>${esc(item.name)} · ${point.date} · ${point.correct}/${point.answered} (${percent(point.accuracy)})</title>
      </circle>`).join("");
    return `
      <polyline points="${path}" fill="none" stroke="${style.stroke}" stroke-width="2"
        stroke-dasharray="${style.dash}" stroke-linejoin="round" stroke-linecap="round" />
      ${dots}`;
  }).join("");

  const legend = drawn.map((item, position) => {
    const style = STYLES[position % STYLES.length];
    return `
      <li class="chart__key">
        <svg width="26" height="10" aria-hidden="true"><line x1="1" x2="25" y1="5" y2="5" stroke="${style.stroke}" stroke-width="2" stroke-dasharray="${style.dash}" /></svg>
        <bdi>${esc(item.name)}</bdi>
      </li>`;
  }).join("");

  const label = drawn
    .map((item) => `${item.name}: ${item.points.map((p) => `${p.date} ${percent(p.accuracy)}`).join(", ")}`)
    .join("; ");

  return `
    <figure class="chart" dir="ltr">
      <svg viewBox="0 0 ${WIDTH} ${HEIGHT}" role="img" aria-label="${esc(label)}" style="color: var(--ink-2)">
        <line x1="${PAD.left}" x2="${PAD.left}" y1="${PAD.top}" y2="${HEIGHT - PAD.bottom}" stroke="currentColor" stroke-opacity="0.4" />
        ${grid}
        ${ticks}
        ${lines}
      </svg>
      <ul class="chart__legend">${legend}</ul>
    </figure>`;
}

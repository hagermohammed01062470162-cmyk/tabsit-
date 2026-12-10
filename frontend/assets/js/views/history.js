/**
 * history.js — every question asked and every quiz generated, newest first.
 *
 * The list is the stored activity feed from GET /api/activity: the same rows
 * the dashboard previews, without the limit of eight. Nothing is generated on
 * this screen.
 */

import api from "../api.js";
import { esc, relativeTime } from "../datetime.js";

const $ = (id) => document.getElementById(id);
const icon = (id) => `<svg class="ic" aria-hidden="true"><use href="#i-${id}" /></svg>`;

let ctx = null;
let wired = false;

export function initHistory(context) {
  if (wired) return;
  wired = true;
  ctx = context;
}

function absolute(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("en-US", {
    weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
}

function row(event) {
  const isAsk = event.type === "ask";
  const label = isAsk ? `You asked: ${event.text}` : event.text;
  const meta = event.subject || (isAsk ? "" : "no subject");
  return `
    <div class="act ${isAsk ? "act--ask" : ""}">
      <span class="act__icon">${icon(isAsk ? "chat" : "quiz")}</span>
      <span class="act__text">
        <bdi dir="auto">${esc(label)}</bdi>
        ${meta ? `<small class="act__sub" dir="auto">${esc(meta)}</small>` : ""}
      </span>
      <span class="act__time" title="${esc(absolute(event.at))}">${esc(relativeTime(event.at))}</span>
    </div>`;
}

export async function openHistory() {
  ctx.show("view-history");
  const list = $("historyList");
  const count = $("historyCount");
  count.textContent = "";
  list.innerHTML = `<div class="empty" style="grid-column:1/-1"><span>Loading your history…</span></div>`;

  let items = [];
  try {
    items = await api.getActivity(100);
  } catch (error) {
    list.innerHTML = `<div class="empty" style="grid-column:1/-1"><strong>The API did not answer</strong><span>${esc(error.message)}</span></div>`;
    return;
  }

  if (!items.length) {
    list.innerHTML = `
      <div class="empty" style="grid-column:1/-1">
        ${icon("history")}
        <strong>No activity yet</strong>
        <span>Ask a question or take a quiz and it lands here, with the subject it came from.</span>
      </div>`;
    return;
  }

  const questions = items.filter((e) => e.type === "ask").length;
  const quizzes = items.filter((e) => e.type === "quiz").length;
  const parts = [];
  if (questions) parts.push(`${questions} question${questions === 1 ? "" : "s"}`);
  if (quizzes) parts.push(`${quizzes} quiz${quizzes === 1 ? "" : "zes"}`);
  count.textContent = parts.length ? `${parts.join(" · ")} in the last ${items.length} events` : `${items.length} events`;
  list.innerHTML = items.map(row).join("");
}

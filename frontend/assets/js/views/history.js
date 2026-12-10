/**
 * history.js — every question asked, quiz generated and planner change.
 *
 * The list is the stored activity feed from GET /api/activity, searched and
 * filtered by the API. A line opens in place to show what it showed then (an
 * answer with its quotes, or a quiz's score and topics), and can be deleted.
 * Deleting a line never deletes the quiz or the file behind it.
 */

import api from "../api.js";
import { pageBadge, qualityNote } from "../citation.js";
import { esc, relativeTime } from "../datetime.js";
import { formatText } from "../richtext.js";

const $ = (id) => document.getElementById(id);
const icon = (id) => `<svg class="ic" aria-hidden="true"><use href="#i-${id}" /></svg>`;

/** How many lines the screen asks for. */
const LIMIT = 200;
const DELETE_TITLE = "يحذف السطر ده من السجل بس. الاختبار أو الملف اللي وراه مش بيتمسح.";

let ctx = null;
let wired = false;
let searchTimer = null;
let items = [];

export function initHistory(context) {
  if (wired) return;
  wired = true;
  ctx = context;
  $("historyFilters").addEventListener("submit", (event) => { event.preventDefault(); load(); });
  $("historyQuery").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(load, 250);
  });
  for (const id of ["historyKind", "historySubject", "historySince", "historyUntil"]) {
    $(id).addEventListener("change", load);
  }
  $("historyList").addEventListener("click", onListClick);
  $("historyList").addEventListener("keydown", (event) => {
    if ((event.key === "Enter" || event.key === " ") && event.target.matches("[data-open]")) {
      event.preventDefault();
      toggleDetail(event.target);
    }
  });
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
  const opens = event.type === "ask" || event.type === "quiz";
  return `
    <div class="act ${isAsk ? "act--ask" : ""}" data-row="${esc(event.id)}"${opens ? ` data-open="${esc(event.id)}" role="button" tabindex="0" aria-expanded="false"` : ""}>
      <span class="act__icon">${icon(isAsk ? "chat" : "quiz")}</span>
      <span class="act__text">
        <bdi dir="auto">${esc(label)}</bdi>
        ${meta ? `<small class="act__sub" dir="auto">${esc(meta)}</small>` : ""}
      </span>
      <span class="act__time" title="${esc(absolute(event.at))}">${esc(relativeTime(event.at))}</span>
      <button class="btn btn--soft" type="button" data-delete="${esc(event.id)}" title="${esc(DELETE_TITLE)}">حذف</button>
    </div>`;
}

/** The same quote markup the Ask screen uses: badge, file name, quote. */
function citations(list) {
  return (list || []).map((c) => `
    <figure class="cite">
      <div class="cite__text" dir="auto">${formatText(c.quote)}</div>
      <figcaption class="cite__meta">
        ${pageBadge(c.page_kind, c.page)}
        <span class="cite__src" dir="auto">${esc(c.material)}</span>
      </figcaption>
      ${qualityNote(c.text_quality)}
    </figure>`).join("");
}

function askDetail(detail) {
  if (Array.isArray(detail.answers)) {
    const found = detail.answers.filter((item) => item.found);
    const missing = detail.answers.filter((item) => !item.found).map((item) => item.subject_name);
    return found.map((item) => `
        <p class="tagline"><bdi>${esc(item.subject_name)}</bdi></p>
        <div class="answer__text">${formatText(item.answer)}</div>
        ${citations(item.citations)}`).join("")
      + (missing.length
        ? `<p class="muted" dir="rtl">مش موجودة في: ${missing.map((name) => `<bdi>${esc(name)}</bdi>`).join("، ")}</p>`
        : "");
  }
  if (!detail.answer) {
    return `<p class="muted" dir="rtl">السطر ده اتسجل قبل ما السجل يحفظ الإجابات، فمفيش إجابة محفوظة له.</p>`;
  }
  return `<div class="answer__text">${formatText(detail.answer)}</div>${citations(detail.citations)}`;
}

function quizDetail(detail) {
  if (!detail.quiz_exists) {
    return `<p class="muted" dir="rtl">الاختبار ده مبقاش موجود.</p>`;
  }
  const topics = (detail.topics || []).map((topic) => `<bdi>${esc(topic)}</bdi>`).join("، ");
  return `
    <p class="answer__text" dir="rtl">${esc(`جاوبت ${detail.answered} من ${detail.question_count}، منهم ${detail.correct} صح.`)}</p>
    ${topics ? `<p class="muted" dir="rtl">المواضيع: ${topics}</p>` : ""}
    <div class="formrow">
      <button class="btn btn--soft btn--small" type="button" data-open-quiz="${esc(detail.quiz_id)}">افتح الاختبار</button>
    </div>`;
}

async function toggleDetail(rowElement) {
  const id = rowElement.dataset.open;
  const open = $("historyList").querySelector(`[data-detail-for="${CSS.escape(id)}"]`);
  if (open) {
    open.remove();
    rowElement.setAttribute("aria-expanded", "false");
    return;
  }
  rowElement.setAttribute("aria-expanded", "true");
  rowElement.insertAdjacentHTML("afterend", `<div class="act__detail" data-detail-for="${esc(id)}"><span class="tagline">Loading…</span></div>`);
  const panel = $("historyList").querySelector(`[data-detail-for="${CSS.escape(id)}"]`);
  try {
    const event = await api.getActivityItem(id);
    panel.innerHTML = event.type === "quiz" ? quizDetail(event.detail) : askDetail(event.detail);
    panel.dataset.subject = event.subject_id || "";
    panel.dataset.answered = event.detail.answered ?? "";
    panel.dataset.correct = event.detail.correct ?? "";
  } catch (error) {
    panel.innerHTML = `<p class="muted" dir="auto">${esc(error.message || "مقدرتش أفتح السطر ده.")}</p>`;
  }
}

async function onListClick(event) {
  const remove = event.target.closest("[data-delete]");
  if (remove) {
    event.stopPropagation();
    if (!remove.dataset.armed) {
      remove.dataset.armed = "1";
      remove.textContent = "متأكد؟";
      return;
    }
    remove.disabled = true;
    try {
      await api.deleteActivityItem(remove.dataset.delete);
      const id = remove.dataset.delete;
      $("historyList").querySelector(`[data-row="${CSS.escape(id)}"]`)?.remove();
      $("historyList").querySelector(`[data-detail-for="${CSS.escape(id)}"]`)?.remove();
      items = items.filter((item) => item.id !== id);
      renderCount();
      if (!items.length) renderEmpty();
      ctx.refreshDashboard();
    } catch (error) {
      remove.disabled = false;
      ctx.toast(error.message || "مقدرتش أحذف السطر ده.");
    }
    return;
  }
  const quiz = event.target.closest("[data-open-quiz]");
  if (quiz) {
    const panel = quiz.closest("[data-detail-for]");
    await ctx.quizFor(panel.dataset.subject || null, {
      quizId: quiz.dataset.openQuiz,
      answered: Number(panel.dataset.answered) || 0,
      correct: Number(panel.dataset.correct) || 0,
    });
    return;
  }
  const line = event.target.closest("[data-open]");
  if (line) await toggleDetail(line);
}

function filters() {
  return {
    q: $("historyQuery").value.trim(),
    kind: $("historyKind").value,
    subjectId: $("historySubject").value,
    since: $("historySince").value,
    until: $("historyUntil").value,
  };
}

const filtered = () => {
  const f = filters();
  return Boolean(f.q || f.kind || f.subjectId || f.since || f.until);
};

function renderCount() {
  const questions = items.filter((e) => e.type === "ask").length;
  const quizzes = items.filter((e) => e.type === "quiz").length;
  const parts = [];
  if (questions) parts.push(`${questions} question${questions === 1 ? "" : "s"}`);
  if (quizzes) parts.push(`${quizzes} quiz${quizzes === 1 ? "" : "zes"}`);
  $("historyCount").textContent = parts.length ? parts.join(" · ") : items.length ? `${items.length} events` : "";
}

function renderEmpty() {
  $("historyList").innerHTML = filtered()
    ? `<div class="empty" style="grid-column:1/-1"><span dir="rtl">مفيش حاجة مطابقة للفلتر ده.</span></div>`
    : `
      <div class="empty" style="grid-column:1/-1">
        ${icon("history")}
        <strong>No activity yet</strong>
        <span>Ask a question or take a quiz and it lands here, with the subject it came from.</span>
      </div>`;
}

async function load() {
  const list = $("historyList");
  try {
    items = await api.getActivity(LIMIT, filters());
  } catch (error) {
    list.innerHTML = `<div class="empty" style="grid-column:1/-1"><strong>The API did not answer</strong><span>${esc(error.message)}</span></div>`;
    return;
  }
  renderCount();
  if (!items.length) {
    renderEmpty();
    return;
  }
  list.innerHTML = items.map(row).join("");
}

export async function openHistory() {
  ctx.show("view-history");
  $("historyCount").textContent = "";
  $("historyList").innerHTML = `<div class="empty" style="grid-column:1/-1"><span>Loading your history…</span></div>`;
  try {
    const subjects = await api.getSubjects();
    const current = $("historySubject").value;
    $("historySubject").innerHTML = `<option value="" dir="rtl">كل المواد</option>`
      + subjects.map((s) => `<option value="${esc(s.id)}" dir="auto">${esc(s.name)}</option>`).join("");
    if (subjects.some((s) => s.id === current)) $("historySubject").value = current;
  } catch {
    $("historySubject").innerHTML = `<option value="" dir="rtl">كل المواد</option>`;
  }
  await load();
}

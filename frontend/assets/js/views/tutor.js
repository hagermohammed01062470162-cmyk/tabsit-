/**
 * tutor.js — the AI Tutor screen.
 *
 * One subject at a time. The answer comes back with the teaching strategy that
 * shaped it, the steps of that strategy, and the passages it was built on, so a
 * student can check the page instead of trusting the paragraph.
 */

import api from "../api.js";
import { qualityNote } from "../citation.js";
import { esc } from "../datetime.js";
import { formatText } from "../richtext.js";

const $ = (id) => document.getElementById(id);
const icon = (id) => `<svg class="ic" aria-hidden="true"><use href="#i-${id}" /></svg>`;

/** How many earlier turns are sent back with the next question. */
const HISTORY_LIMIT = 8;

let ctx = null;
let wired = false;
let subjectId = null;
let history = [];

export function initTutor(context) {
  if (wired) return;
  wired = true;
  ctx = context;

  $("tutorSubject").addEventListener("change", () => {
    subjectId = $("tutorSubject").value;
    resetThread();
  });
  $("tutorClear").addEventListener("click", () => {
    resetThread();
    $("tutorInput").focus({ preventScroll: true });
  });
  $("tutorForm").addEventListener("submit", onSubmit);
  $("openTutorBtn").addEventListener("click", () => openTutor());
}

function resetThread() {
  history = [];
  $("tutorThread").innerHTML = "";
}

export async function openTutor(preferredId) {
  ctx.show("view-tutor");
  const select = $("tutorSubject");

  let subjects = [];
  try {
    subjects = await api.getSubjects();
  } catch (error) {
    $("tutorBtn").disabled = true;
    $("tutorThread").innerHTML = `<div class="card notfound"><h3>The API did not answer</h3><p>${esc(error.message)}</p></div>`;
    return;
  }

  select.innerHTML = subjects
    .map((s) => `<option value="${s.id}" dir="auto">${esc(s.name)}</option>`)
    .join("");
  if (preferredId && subjects.some((s) => s.id === preferredId)) select.value = preferredId;
  select.disabled = !subjects.length;

  if (!subjects.length) {
    $("tutorBtn").disabled = true;
    $("tutorThread").innerHTML = `
      <div class="card notfound">
        <span class="notfound__icon">${icon("layers")}</span>
        <h3>Nothing to explain yet</h3>
        <p>Create a subject and upload a PDF or a photo, then come back here.</p>
      </div>`;
    return;
  }

  $("tutorBtn").disabled = false;
  subjectId = select.value;
  resetThread();
  $("tutorInput").focus({ preventScroll: true });
}

async function onSubmit(event) {
  event.preventDefault();
  const message = $("tutorInput").value.trim();
  if (!message || !subjectId) return;

  const button = $("tutorBtn");
  const label = button.textContent;
  button.disabled = true;
  button.textContent = "Explaining…";
  $("tutorHint").textContent = "Reading your pages…";

  const thread = $("tutorThread");
  thread.insertAdjacentHTML("beforeend", `
    <div class="tutor__turn">
      <p class="tutor__ask" dir="auto">${esc(message)}</p>
      <article class="card" id="tutorPending">
        <span class="tagline">Thinking it through from your own pages…</span>
      </article>
    </div>`);
  $("tutorInput").value = "";

  try {
    const answer = await api.agentChat(subjectId, message, history.slice(-HISTORY_LIMIT));
    const pending = $("tutorPending");
    if (pending) pending.outerHTML = renderAnswer(answer);
    history.push({ role: "user", content: message });
    history.push({ role: "assistant", content: answer.answer });
  } catch (error) {
    const pending = $("tutorPending");
    const box = `<div class="card notfound">
        ${icon("doc")}
        <h3>The explanation did not come through</h3>
        <p>${esc(error.message || "The API refused the request.")}</p>
      </div>`;
    if (pending) pending.outerHTML = box;
    else thread.insertAdjacentHTML("beforeend", box);
  } finally {
    button.disabled = false;
    button.textContent = label;
    $("tutorHint").textContent = "";
  }
}

function renderAnswer(answer) {
  const sources = (answer.sources || []).map((source) => `
    <figure class="cite">
      <div class="cite__text" dir="auto">${formatText(source.quote)}</div>
      <figcaption class="cite__meta">
        <span class="pagebadge">صفحة ${esc(source.page)}</span>
        <span class="cite__src" dir="auto">${esc(source.material)}</span>
      </figcaption>
      ${qualityNote(source.text_quality)}
    </figure>`).join("");

  const steps = (answer.steps || []).length
    ? `<ol class="steps">${answer.steps.map((step) => `<li dir="auto">${esc(step)}</li>`).join("")}</ol>`
    : "";

  const strategy = answer.strategy_name
    ? `<span class="answer__badge">${icon("sparkles")} ${esc(answer.strategy_name)}</span>`
    : `<span class="answer__badge">${icon("sparkles")} من مادتك</span>`;

  const family = answer.strategy_family_label
    ? `<span class="tagline">${esc(answer.strategy_family_label)}</span>`
    : "";

  // Why this strategy, and the short sequence it belongs to: the student sees
  // the reasoning instead of a label that appeared from nowhere.
  const planSteps = answer.plan || [];
  const plan = planSteps.length > 1
    ? `<ol class="plan">${planSteps
        .map(
          (step, position) =>
            `<li dir="auto"><span class="plan__name">${esc(step.name)}</span>` +
            `<span class="plan__why">${esc(step.reason)}</span>` +
            (position === 0 ? `<span class="plan__now">دلوقتي</span>` : "") +
            `</li>`
        )
        .join("")}</ol>`
    : answer.strategy_reason
      ? `<p class="plan__why" dir="auto">${esc(answer.strategy_reason)}</p>`
      : "";

  const numbers = (answer.unsourced_numbers || []).length
    ? `<p class="cite__note" dir="auto">الإجابة فيها أرقام مش موجودة في مادتك: ${esc(
        (answer.unsourced_numbers || []).join("، ")
      )}. تحقّق منها في الكتاب قبل ما تحفظها.</p>`
    : "";

  const shapeNote = answer.structure_missing
    ? `<p class="cite__note" dir="auto">الاستراتيجية دي بتطلب شكل منظم (شجرة أو خطوات مرقّمة أو مكوّنات)، والإجابة رجعت نص عادي.</p>`
    : "";

  const none = sources
    ? ""
    : `<p class="muted">No passage from this subject's pages backs this answer. Treat it as an explanation, not a citation.</p>`;

  return `
    <article class="card answer">
      <div class="answer__head">
        ${strategy}
        ${family}
        <span class="tagline">${esc(answer.language === "en" ? "English" : "العربية")}</span>
      </div>
      ${plan}
      <div class="answer__text">${formatText(answer.answer)}</div>
      ${shapeNote}
      ${numbers}
      ${steps}
      ${sources}
      ${none}
    </article>`;
}

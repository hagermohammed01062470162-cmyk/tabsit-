/**
 * ask.js — the Ask screen: one question, an answer from your own pages,
 * the page badge and the verbatim passage it came from.
 */

import { skeletonAnswer } from "../motion.js";
import api from "../api.js";
import { qualityNote } from "../citation.js";
import { formatText } from "../richtext.js";
import { esc } from "../datetime.js";

const $ = (id) => document.getElementById(id);
const icon = (id) => `<svg class="ic" aria-hidden="true"><use href="#i-${id}" /></svg>`;

let ctx = null;
let wired = false;
let subjectId = null;
let lastQuestion = "";

export function initAsk(context) {
  if (wired) return;
  wired = true;
  ctx = context;

  $("askSubject").addEventListener("change", () => { subjectId = $("askSubject").value; });

  $("askForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const question = $("askInput").value.trim();
    if (!question || !subjectId) return;
    lastQuestion = question;

    const button = $("askBtn");
    button.disabled = true;
    $("askHint").textContent = "Searching your pages…";
    $("askResult").innerHTML = skeletonAnswer();

    try {
      const result = await api.ask(subjectId, question);
      renderAnswer(result);
      ctx.refreshDashboard();
    } catch (error) {
      $("askResult").innerHTML = `
        <div class="card notfound">
          ${icon("doc")}
          <h3>The question did not go through</h3>
          <p>${esc(error.message || "The API refused the request.")}</p>
        </div>`;
    } finally {
      button.disabled = false;
      $("askHint").textContent = "";
    }
  });
}

function renderAnswer(result) {
  const box = $("askResult");
  if (!result.found) {
    box.innerHTML = `
      <div class="card notfound">
        <span class="notfound__icon">${icon("book")}</span>
        <h3 dir="auto">لم أجد هذه المعلومة في مادتك</h3>
        <p>This question is not covered by the material in this subject. Try different wording, or upload the pages that cover it.</p>
        ${result.external_available
          ? `<div class="outside__ask">
          <button class="btn btn--soft" type="button" id="searchOutside">${icon("globe")} ابحث خارج موادك</button>
          <span class="tagline">اختياري: بحث في الويب، منفصل تمامًا عن موادك</span>
        </div>`
          : ""}
        <div id="outsideResult"></div>
      </div>`;
    const outside = $("searchOutside");
    if (outside) outside.addEventListener("click", searchOutside);
    return;
  }

  const citations = result.citations.map((c) => `
    <figure class="cite">
      <div class="cite__text" dir="auto">${formatText(c.quote)}</div>
      <figcaption class="cite__meta">
        <span class="pagebadge">صفحة ${c.page}</span>
        <span class="cite__src" dir="auto">${esc(c.material)}</span>
      </figcaption>
      ${qualityNote(c.text_quality)}
    </figure>`).join("");

  box.innerHTML = `
    <article class="card answer">
      <div class="answer__head">
        <span class="answer__badge">${icon("check-circle")} من مادتك</span>
        <span class="tagline">${result.latency_ms} ms · ${esc(result.model || "local")}</span>
      </div>
      <div class="answer__text">${formatText(result.answer)}</div>
      ${citations}
    </article>`;
}

async function searchOutside() {
  const button = $("searchOutside");
  const target = $("outsideResult");
  if (!button || !subjectId) return;
  button.disabled = true;
  const original = button.innerHTML;
  button.textContent = "أبحث خارج موادك…";
  target.innerHTML = "";
  try {
    const result = await api.askExternal(subjectId, lastQuestion);
    target.innerHTML = renderOutside(result);
  } catch (error) {
    target.innerHTML = `
      <div class="outside outside--blocked">
        <p class="outside__text" dir="auto">${esc(error.message || "البحث الخارجي غير متاح الآن.")}</p>
      </div>`;
  } finally {
    button.disabled = false;
    button.innerHTML = original;
  }
}

function renderOutside(result) {
  const sources = (result.sources || []).length
    ? `<ul class="outside__sources">
        ${result.sources.map((source) => `
          <li><a href="${esc(source.url)}" target="_blank" rel="noopener noreferrer"><bdi dir="auto">${esc(source.title)}</bdi></a></li>`).join("")}
      </ul>`
    : "";
  const note = result.refused
    ? ""
    : `<p class="outside__note">جواب من الويب، وليس من موادّك، ولا يعتمد على صفحاتك.</p>`;
  return `
    <article class="outside">
      <div class="outside__head">
        <span class="outside__badge">${icon("globe")} من خارج موادك</span>
        <span class="tagline">${esc(result.provider || "web")}</span>
      </div>
      <p class="outside__text" dir="auto">${esc(result.answer)}</p>
      ${sources}
      ${note}
    </article>`;
}

export async function openAsk(preferredId) {
  ctx.show("view-ask");
  $("askResult").innerHTML = "";
  const select = $("askSubject");

  let subjects = [];
  try {
    subjects = await api.getSubjects();
  } catch (error) {
    $("askBtn").disabled = true;
    $("askResult").innerHTML = `<div class="card notfound"><h3>The API did not answer</h3><p>${esc(error.message)}</p></div>`;
    return;
  }

  select.innerHTML = subjects
    .map((s) => `<option value="${s.id}" dir="auto">${esc(s.name)}</option>`)
    .join("");
  if (preferredId && subjects.some((s) => s.id === preferredId)) select.value = preferredId;
  select.disabled = !subjects.length;

  if (!subjects.length) {
    $("askBtn").disabled = true;
    $("askSub").textContent = "Create a subject and upload a PDF or an image first.";
    $("askResult").innerHTML = `
      <div class="card notfound">
        <span class="notfound__icon">${icon("layers")}</span>
        <h3>Nothing to ask yet</h3>
        <p>Upload a PDF or an image in a subject, then come back here.</p>
      </div>`;
    return;
  }

  $("askBtn").disabled = false;
  subjectId = select.value;
  // The subject is shown in its own select above; the sentence stays English.
  $("askSub").textContent = "Answers come only from your own material, with the page they came from.";
  $("askInput").focus({ preventScroll: true });
}

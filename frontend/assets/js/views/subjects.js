/**
 * subjects.js — the Subjects list and one subject's material.
 * Data comes from api.js; this file only renders and listens.
 */

import api from "../api.js";
import { esc, isolate } from "../datetime.js";

const $ = (id) => document.getElementById(id);
const icon = (id) => `<svg class="ic" aria-hidden="true"><use href="#i-${id}" /></svg>`;

let ctx = null;
let wired = false;
let openId = null;

export function initSubjects(context) {
  if (wired) return;
  wired = true;
  ctx = context;

  $("newSubjectBtn").addEventListener("click", () => {
    const form = $("newSubjectForm");
    form.hidden = !form.hidden;
    if (!form.hidden) $("subjectName").focus();
  });
  $("cancelSubject").addEventListener("click", () => { $("newSubjectForm").hidden = true; });

  $("newSubjectForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = $("subjectName");
    const name = input.value.trim();
    if (!name) return;
    const button = event.submitter || $("newSubjectForm").querySelector("button[type=submit]");
    button.disabled = true;
    try {
      await api.createSubject(name);
      input.value = "";
      $("newSubjectForm").hidden = true;
      ctx.toast("Subject created.");
      await openSubjects();
      ctx.refreshDashboard();
    } catch (error) {
      ctx.toast(error.message || "Could not create the subject.");
    } finally {
      button.disabled = false;
    }
  });

  $("subjectList").addEventListener("click", async (event) => {
    const del = event.target.closest("[data-del]");
    if (del) {
      event.stopPropagation();
      const name = del.dataset.name;
      if (!window.confirm(`Delete "${name}" and every file in it?`)) return;
      try {
        await api.deleteSubject(del.dataset.del);
        ctx.toast("Subject deleted.");
        await openSubjects();
        ctx.refreshDashboard();
      } catch (error) {
        ctx.toast(error.message || "Could not delete the subject.");
      }
      return;
    }
    const card = event.target.closest("[data-open]");
    if (card) await openSubject(card.dataset.open);
  });

  $("subjectList").addEventListener("keydown", async (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const card = event.target.closest("[data-open]");
    if (!card) return;
    event.preventDefault();
    await openSubject(card.dataset.open);
  });

  $("backToSubjects").addEventListener("click", () => openSubjects());
  $("openAsk").addEventListener("click", () => ctx.askFor(openId));
  $("openQuiz").addEventListener("click", () => ctx.quizFor(openId));

  $("pdfInput").addEventListener("change", () => {
    const file = $("pdfInput").files[0];
    $("uploadName").textContent = file ? file.name : "No file chosen";
  });

  $("uploadForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = $("pdfInput").files[0];
    if (!file) { ctx.toast("Choose a file first."); return; }
    const isPdf = /\.pdf$/i.test(file.name) || file.type === "application/pdf";
    const isImage = /\.(jpe?g|png|webp)$/i.test(file.name) || /^image\/(jpeg|png|webp)$/.test(file.type);
    if (!isPdf && !isImage) {
      ctx.toast("That file is not a PDF or a supported image.");
      return;
    }
    const button = $("uploadBtn");
    button.disabled = true;
    button.textContent = "Uploading…";
    try {
      const material = await api.uploadMaterial(openId, file, $("visionMode").value);
      $("pdfInput").value = "";
      $("uploadName").textContent = "No file chosen";
      const read = material.vision_pages
        ? `, ${material.vision_pages} page${material.vision_pages === 1 ? "" : "s"} read from images`
        : "";
      const failed = material.vision_failed
        ? `, ${material.vision_failed} image page${material.vision_failed === 1 ? "" : "s"} could not be read`
        : "";
      ctx.toast(`${material.filename}: ${material.page_count} pages, ${material.chunk_count} passages${read}${failed}.`);
      await openSubject(openId, { keepScroll: true });
      ctx.refreshDashboard();
    } catch (error) {
      ctx.toast(error.message || "The upload failed.");
    } finally {
      button.disabled = false;
      button.textContent = "Upload";
    }
  });
}

function matMeta(m) {
  const size = m.kind === "image" ? "image" : `${m.page_count} pages`;
  const vision = m.vision_pages
    ? ` · ${m.vision_pages} page${m.vision_pages === 1 ? "" : "s"} read from images`
    : "";
  const failed = m.vision_failed ? ` · ${m.vision_failed} image page${m.vision_failed === 1 ? "" : "s"} unread` : "";
  return `${size} · ${m.chunk_count} passages · ${m.char_count.toLocaleString()} characters${vision}${failed}`;
}

function emptySubjects() {
  return `<div class="empty" style="grid-column:1/-1">
    ${icon("layers")}
    <strong>No subjects yet</strong>
    <span>Create a subject, upload a PDF or an image, then ask it questions.</span>
  </div>`;
}

export async function openSubjects() {
  ctx.show("view-subjects");
  const box = $("subjectList");
  box.innerHTML = `<div class="empty" style="grid-column:1/-1"><span>Loading your subjects…</span></div>`;
  let subjects;
  try {
    subjects = await api.getSubjects();
  } catch (error) {
    box.innerHTML = `<div class="empty" style="grid-column:1/-1"><strong>The API did not answer</strong><span>${esc(error.message)}</span></div>`;
    return;
  }
  if (!subjects.length) { box.innerHTML = emptySubjects(); return; }

  box.innerHTML = subjects.map((s, i) => {
    // progress is null until a topic in this subject has been answered: an
    // unmeasured subject shows a dash, never a 0% that looks like a result.
    const measured = s.progress !== null && s.progress !== undefined;
    return `
    <article class="subj stagger" style="--i:${i}" data-open="${s.id}" role="button" tabindex="0">
      <span class="subj__icon">${icon(s.icon)}</span>
      <div class="subj__body">
        <h3 class="subj__name" dir="auto">${esc(s.name)}</h3>
        <p class="subj__status">${esc(s.status)}</p>
        <div class="subj__meter">
          <div class="subj__bar" role="img" aria-label="${measured ? `Mastery ${s.progress}%` : "No mastery measured yet"}">
            <span class="subj__fill" style="transform:scaleX(${measured ? s.progress / 100 : 0})"></span>
          </div>
          <span class="subj__pct">${measured ? `${s.progress}%` : "—"}</span>
        </div>
      </div>
      <button class="iconbtn subj__del" type="button" data-del="${s.id}" data-name="${esc(s.name)}" aria-label="Delete ${esc(s.name)}">${icon("trash")}</button>
    </article>`;
  }).join("");
}

export async function openSubject(subjectId, { keepScroll = false } = {}) {
  openId = subjectId;
  ctx.show("view-subject");
  if (!keepScroll) window.scrollTo({ top: 0, behavior: "smooth" });

  const list = $("materialList");
  list.innerHTML = `<li class="mats__empty">Loading…</li>`;

  let subjects = [];
  let materials = [];
  try {
    [subjects, materials] = await Promise.all([api.getSubjects(), api.getMaterials(subjectId)]);
  } catch (error) {
    list.innerHTML = `<li class="mats__empty">${esc(error.message)}</li>`;
    return;
  }
  const subject = subjects.find((s) => s.id === subjectId);
  $("subjectTitle").textContent = subject ? subject.name : "Subject";
  $("subjectSub").textContent = subject ? subject.status : "";
  $("matCount").textContent = materials.length
    ? `${materials.length} file${materials.length === 1 ? "" : "s"} · ${materials.reduce((n, m) => n + m.page_count, 0)} pages`
    : "no material yet";

  if (!materials.length) {
    list.innerHTML = `<li class="mats__empty">No material yet. Upload a lecture, a chapter, or a photo of the board.</li>`;
    return;
  }

  list.innerHTML = materials.map((m) => `
    <li class="mat">
      <span class="mat__icon">${icon("doc")}</span>
      <span class="mat__body">
        <span class="mat__name">${isolate(m.filename)}</span>
        <span class="mat__meta">${matMeta(m)}</span>
      </span>
      <button class="iconbtn mat__del" type="button" data-mat="${m.id}" data-name="${esc(m.filename)}" aria-label="Delete ${esc(m.filename)}">${icon("trash")}</button>
    </li>`).join("");

  list.querySelectorAll("[data-mat]").forEach((button) => {
    button.addEventListener("click", async () => {
      if (!window.confirm(`Delete "${button.dataset.name}"?`)) return;
      button.disabled = true;
      try {
        await api.deleteMaterial(button.dataset.mat);
        ctx.toast("File deleted.");
        await openSubject(subjectId, { keepScroll: true });
        ctx.refreshDashboard();
      } catch (error) {
        button.disabled = false;
        ctx.toast(error.message || "Could not delete the file.");
      }
    });
  });
}

export function currentSubjectId() {
  return openId;
}

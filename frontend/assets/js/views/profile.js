/**
 * profile.js — the Learning Profile, built from the mastery table.
 *
 * Every number here is read from GET /api/subjects and
 * GET /api/subjects/{id}/mastery, which only holds topics the student has
 * actually answered. A subject the student has not quizzed has no mastery row,
 * so the screen says "no quiz yet" instead of drawing a 0%.
 */

import api from "../api.js";
import { progressChart } from "../chart.js";
import { esc, relativeTime } from "../datetime.js";

const $ = (id) => document.getElementById(id);
const icon = (id) => `<svg class="ic" aria-hidden="true"><use href="#i-${id}" /></svg>`;
const REVIEW_LINE = 0.55;

let ctx = null;
let wired = false;
// The per-subject daily points, read once per visit and redrawn on selection.
let histories = [];

export function initProfile(context) {
  if (wired) return;
  wired = true;
  ctx = context;
  $("profileBody").addEventListener("click", onReset);
  $("profileBody").addEventListener("change", (event) => {
    if (event.target.id === "progressSubject") drawChart(event.target.value);
  });
}

/** The chart for every subject, or for the one picked; the sentence when empty. */
function drawChart(choice = "") {
  const box = $("progressChart");
  if (!box) return;
  const shown = histories.filter((item) => item.points.length && (!choice || item.id === choice));
  box.innerHTML = shown.length
    ? progressChart(shown)
    : `<p class="mats__empty" dir="rtl">مفيش إجابات لسه. خد اختبار قصير والشكل ده هيتكوّن.</p>`;
}

function chartCard(subjects) {
  return `
    <section class="card">
      <div class="card__head">
        <h3 class="card__title">${icon("chart")}Progress over time</h3>
        <select id="progressSubject" aria-label="Subject shown in the chart">
          <option value="" dir="rtl">كل المواد</option>
          ${subjects.map((s) => `<option value="${esc(s.id)}" dir="auto">${esc(s.name)}</option>`).join("")}
        </select>
      </div>
      <p class="tagline">Share of answers that were right, per day, over the last 90 days.</p>
      <div id="progressChart"></div>
    </section>`;
}

/** صفّر asks once in place (متأكد؟), then forgets the topic or the subject. */
async function onReset(event) {
  const button = event.target.closest("[data-reset-subject]");
  if (!button) return;
  if (!button.dataset.armed) {
    button.dataset.armed = "1";
    button.textContent = "متأكد؟";
    return;
  }
  button.disabled = true;
  const topic = button.dataset.resetTopic || null;
  try {
    await api.resetMastery(button.dataset.resetSubject, topic);
    await openProfile();
    ctx.refreshDashboard();
  } catch (error) {
    button.disabled = false;
    ctx.toast(error.message || "مقدرتش أصفّر الإتقان دلوقتي.");
  }
}

function stat(label, value) {
  return `<li class="stat"><span class="stat__label">${esc(label)}</span><b class="stat__num">${esc(value)}</b></li>`;
}

function masteryRows(rows, subjectId) {
  return `<ul class="mlist">${rows.map((row) => `
    <li class="mrow mrow--reset">
      <span class="mrow__name" dir="auto">${esc(row.topic)}</span>
      <span class="mbar"><span class="mfill" style="--fill:${row.value.toFixed(3)}"></span></span>
      <b class="mrow__val">${Math.round(row.value * 100)}%</b>
      <button class="btn btn--soft btn--small" type="button" data-reset-subject="${esc(subjectId)}" data-reset-topic="${esc(row.topic)}">صفّر</button>
    </li>`).join("")}</ul>`;
}

function subjectBlock(subject, rows) {
  const mean = rows.length
    ? Math.round((rows.reduce((sum, r) => sum + r.value, 0) / rows.length) * 100)
    : null;
  return `
    <div class="pblock">
      <div class="pblock__head">
        <bdi class="pblock__name">${esc(subject.name)}</bdi>
        <span class="tagline">${mean === null
          ? "no quiz yet"
          : `${rows.length} topic${rows.length === 1 ? "" : "s"} · ${mean}% mean`}</span>
        ${rows.length
          ? `<button class="btn btn--soft btn--small" type="button" data-reset-subject="${esc(subject.id)}">صفّر الإتقان</button>`
          : ""}
      </div>
      ${rows.length
        ? masteryRows(rows, subject.id)
        : `<p class="mats__empty">No quiz in this subject yet. Take one and its topics appear here.</p>`}
    </div>`;
}

/** Which explanation actually worked, per subject: accuracy per strategy. */
function strategyCard(data) {
  if (!data || !data.subjects || !data.subjects.length) return "";
  const blocks = data.subjects.map((subject) => {
    const measured = subject.strategies.filter((s) => s.attempts > 0);
    if (!measured.length) return "";
    const rows = measured.map((s) => `
      <li class="mrow">
        <span class="mrow__name" dir="auto">${esc(s.name || s.strategy_id)}${
          s.scope === "account" ? `<span class="tagline"> · all subjects</span>` : ""
        }</span>
        <span class="mbar"><span class="mfill" style="--fill:${s.accuracy.toFixed(3)}"></span></span>
        <b class="mrow__val">${Math.round(s.accuracy * 100)}%</b>
      </li>`).join("");
    const chosen = subject.chosen
      ? `<p class="tagline" style="margin-top:14px">Next explanation: <b dir="auto">${esc(subject.chosen.name)}</b> - ${esc(subject.chosen.reason)}</p>`
      : "";
    return `
      <div class="pblock">
        <div class="pblock__head">
          <bdi class="pblock__name">${esc(subject.name)}</bdi>
        </div>
        <ul class="mlist">${rows}</ul>
        ${chosen}
      </div>`;
  }).join("");
  if (!blocks) return "";
  return `
    <section class="card">
      <div class="card__head">
        <h3 class="card__title">${icon("sparkles")}Which explanation works</h3>
        <span class="tagline">accuracy per strategy, per subject</span>
      </div>
      ${blocks}
    </section>`;
}

export async function openProfile() {
  ctx.show("view-profile");
  const body = $("profileBody");
  const updated = $("profileUpdated");
  updated.textContent = "";
  body.innerHTML = `<div class="card"><div class="empty"><span>Loading your profile…</span></div></div>`;

  let subjects = [];
  try {
    subjects = await api.getSubjects();
  } catch (error) {
    body.innerHTML = `<div class="card"><div class="empty"><strong>The API did not answer</strong><span>${esc(error.message)}</span></div></div>`;
    return;
  }

  const [masteryLists, historyLists] = await Promise.all([
    Promise.all(subjects.map((s) => api.getMastery(s.id).catch(() => []))),
    Promise.all(subjects.map((s) => api.getMasteryHistory(s.id).catch(() => ({ points: [] })))),
  ]);
  histories = subjects.map((s, i) => ({ id: s.id, name: s.name, points: historyLists[i].points || [] }));

  // A mastery row carries its value as `value`; the screen talks about
  // `mastery` everywhere, so it is named once here.
  const topics = subjects.flatMap((s, i) =>
    (masteryLists[i] || []).map((m) => ({ ...m, mastery: m.value, subject: s.name, subjectId: s.id })),
  );

  const answers = topics.reduce((sum, t) => sum + t.attempts, 0);
  const correct = topics.reduce((sum, t) => sum + t.correct, 0);

  if (topics.length) {
    const newest = topics
      .map((t) => t.updated_at)
      .filter(Boolean)
      .sort()
      .pop();
    updated.textContent = newest ? `updated ${relativeTime(newest)}` : "";
  }

  if (!topics.length) {
    body.innerHTML = `${subjects.length ? chartCard(subjects) : ""}
      <section class="card">
        <div class="empty">
          ${icon("chart")}
          <strong>Nothing measured yet</strong>
          <span>${subjects.length
            ? "You have subjects but no graded answers. Take a short quiz and this page fills in with real topic mastery."
            : "Add a subject, upload a PDF or a photo, then take a quiz. Every answer updates this page."}</span>
        </div>
        <div class="formrow" style="justify-content:center">
          <button class="btn btn--primary" type="button" id="profileStart">${subjects.length ? "Take a quiz" : "Add a subject"} ${icon("arrow")}</button>
        </div>
      </section>`;
    $("profileStart").addEventListener("click", () => {
      if (subjects.length) ctx.quizFor(null);
      else ctx.showSubjects();
    });
    drawChart();
    return;
  }

  const mean = Math.round((topics.reduce((sum, t) => sum + t.mastery, 0) / topics.length) * 100);
  const accuracy = answers ? Math.round((correct / answers) * 100) : null;
  const review = topics
    .filter((t) => t.mastery < REVIEW_LINE)
    .sort((a, b) => a.mastery - b.mastery)
    .slice(0, 6);

  body.innerHTML = `${chartCard(subjects)}
    <div class="grid grid--2">
      <section class="card">
        <div class="card__head">
          <h3 class="card__title">${icon("chart")}What Tabsit has measured</h3>
          <span class="tagline">${accuracy === null ? "" : `${accuracy}% correct overall`}</span>
        </div>
        <ul class="stats">
          ${stat("Subjects", String(subjects.length))}
          ${stat("Topics measured", String(topics.length))}
          ${stat("Answers graded", String(answers))}
          ${stat("Correct answers", String(correct))}
          ${stat("Mean topic mastery", `${mean}%`)}
        </ul>
      </section>

      <section class="card">
        <div class="card__head">
          <h3 class="card__title">${icon("warn")}Needs review</h3>
          <span class="tagline">under ${Math.round(REVIEW_LINE * 100)}% mastery</span>
        </div>
        ${review.length
          ? `<ul class="review__list">${review.map((t) => `
              <li class="review__item" title="${esc(t.topic)} — ${Math.round(t.mastery * 100)}% mastery">
                <span class="dot"></span>
                <b dir="auto">${esc(t.topic)}<span class="review__sub"> · ${esc(t.subject)}</span></b>
              </li>`).join("")}</ul>
            <button class="btn btn--soft" type="button" id="profileReview">Quiz the weakest subject ${icon("arrow")}</button>`
          : `<p class="mats__empty">Nothing is under ${Math.round(REVIEW_LINE * 100)}% mastery. Quiz another subject to widen the picture.</p>`}
      </section>
    </div>

    <section class="card">
      <div class="card__head">
        <h3 class="card__title">${icon("layers")}Mastery per subject</h3>
        <span class="tagline">after every graded answer</span>
      </div>
      ${subjects.map((s, i) => subjectBlock(s, masteryLists[i] || [])).join("")}
    </section>`;

  if (review.length) {
    $("profileReview").addEventListener("click", () => ctx.quizFor(review[0].subjectId));
  }

  // Which explanation works: read it, then drop the card in above the mastery list.
  // A failure here must not blank the page, so it is its own read with its own catch.
  api.getStrategyComparison().then((comparison) => {
    const html = strategyCard(comparison);
    const mastery = body.querySelector(".pblock")?.closest("section.card");
    if (html && mastery) mastery.insertAdjacentHTML("beforebegin", html);
  }).catch(() => {});

  drawChart();
}

/**
 * quiz.js — generate a quiz from the subject's pages, one question at a time.
 *
 * Four question types arrive from the API and each is answered its own way:
 * multiple choice and true/false with options, fill in the blank with a single
 * input, short answer with a textarea. The answer key is never in the payload
 * before submit; grading, the expected answer and the quote come back after.
 */

import { skeletonCard } from "../motion.js";
import api from "../api.js";
import { pageBadge } from "../citation.js";
import { esc } from "../datetime.js";

const $ = (id) => document.getElementById(id);
const icon = (id) => `<svg class="ic" aria-hidden="true"><use href="#i-${id}" /></svg>`;
const LETTERS = ["A", "B", "C", "D"];

let ctx = null;
let wired = false;
let quiz = null;
let index = 0;
let results = [];
let subjectId = null;
// One part of a topic, set when the tutor opens a quiz on it; every question is
// about that part. Cleared the next time the quiz screen is opened plainly.
let focus = null;

export function initQuiz(context) {
  if (wired) return;
  wired = true;
  ctx = context;
  $("quizStartBtn").addEventListener("click", () => startQuiz());
  $("quizSubject").addEventListener("change", () => { subjectId = $("quizSubject").value; });
  $("quizEmptyBtn").addEventListener("click", () => ctx.showSubjects());
}

function reset() {
  quiz = null;
  index = 0;
  results = [];
  $("quizCard").hidden = false;
  $("quizStart").hidden = false;
  $("quizBody").hidden = true;
  $("quizBody").innerHTML = "";
  $("quizSummary").hidden = true;
  $("quizSummary").innerHTML = "";
  $("quizProgress").textContent = "";
}

async function startQuiz() {
  $("quizBody").innerHTML = skeletonCard();
  const id = subjectId || $("quizSubject").value;
  if (!id) return;
  $("quizRefusal").hidden = true;
  $("quizRefusal").textContent = "";
  const button = $("quizStartBtn");
  button.disabled = true;
  button.textContent = "Writing questions from your pages…";
  try {
    quiz = await api.createQuiz(id, undefined, focus);
    if (!quiz.questions || !quiz.questions.length) throw new Error("The quiz came back empty.");
    index = 0;
    results = [];
    $("quizStart").hidden = true;
    $("quizSummary").hidden = true;
    $("quizBody").hidden = false;
    renderQuestion();
    ctx.refreshDashboard();
  } catch (error) {
    const message = error.message || "Could not generate the quiz.";
    $("quizRefusal").textContent = message;
    $("quizRefusal").hidden = false;
    ctx.toast(message);
  } finally {
    button.disabled = false;
    button.textContent = "Generate quiz";
  }
}

const TYPE_LABEL = {
  mcq: "Multiple choice",
  true_false: "True or false",
  fill_blank: "Fill in the blank",
  short_answer: "Short answer",
};

const TEXT_LABEL = {
  fill_blank: "Your answer — the missing term",
  short_answer: "Your answer — one or two sentences",
};

function renderQuestion() {
  const question = quiz.questions[index];
  $("quizProgress").textContent = `Question ${index + 1} of ${quiz.questions.length}`;

  // The question text comes from the model and can carry the file name inside
  // an Arabic sentence: isolate that run instead of letting bidi reorder it.
  const questionText = esc(question.question)
    .split(esc(question.material))
    .join(`<bdi>${esc(question.material)}</bdi>`);

  const choices = question.options.length
    ? `<div class="opts" id="opts">
        ${question.options.map((option, i) => `
          <button class="opt" type="button" data-i="${i}">
            <span class="opt__key">${LETTERS[i]}</span>
            <span class="opt__text" dir="auto">${esc(option)}</span>
          </button>`).join("")}
      </div>`
    : `<form class="answerform" id="answerForm" autocomplete="off">
        <label class="field"><span>${TEXT_LABEL[question.type] || "Your answer"}</span>
          ${question.type === "fill_blank"
            ? `<input id="answerInput" type="text" dir="auto" required maxlength="200">`
            : `<textarea id="answerInput" rows="3" dir="auto" required maxlength="2000"></textarea>`}
        </label>
        <div class="formrow">
          <button class="btn btn--primary" type="submit" id="submitAnswer">Submit answer</button>
          <span class="tagline">${question.type === "short_answer" ? "graded against the passage" : "compared with the key term"}</span>
        </div>
      </form>`;

  $("quizBody").innerHTML = `
    <div class="qmeta">
      ${pageBadge(question.page_kind, question.page)}
      <bdi class="cite__src">${esc(question.topic)}</bdi>
      <span class="tagline">${TYPE_LABEL[question.type] || question.type}</span>
    </div>
    <h3 class="qtext" dir="auto">${questionText}</h3>
    ${choices}
    <div class="feedback" id="feedback"></div>`;

  if (question.options.length) $("opts").addEventListener("click", onPick);
  else $("answerForm").addEventListener("submit", onSubmitText);
}

async function onPick(event) {
  const button = event.target.closest(".opt");
  if (!button || button.disabled) return;
  const chosen = Number(button.dataset.i);
  const buttons = [...$("opts").querySelectorAll(".opt")];
  buttons.forEach((item) => { item.disabled = true; });
  button.classList.add("is-chosen");
  try {
    const answer = await api.answerQuiz(quiz.id, quiz.questions[index].id, { chosenIndex: chosen });
    const right = buttons[answer.correct_index];
    right.classList.add("is-correct");
    right.insertAdjacentHTML(
      "beforeend",
      '<svg class="opt__check" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7"/></svg>',
    );
    if (!answer.correct) button.classList.add("is-wrong");
    showFeedback(answer);
  } catch (error) {
    buttons.forEach((item) => { item.disabled = false; });
    button.classList.remove("is-chosen");
    ctx.toast(error.message || "The answer did not go through.");
  }
}

async function onSubmitText(event) {
  event.preventDefault();
  const input = $("answerInput");
  const text = input.value.trim();
  if (!text) return;
  const button = $("submitAnswer");
  button.disabled = true;
  button.textContent = "Grading…";
  input.readOnly = true;
  try {
    const answer = await api.answerQuiz(quiz.id, quiz.questions[index].id, { answerText: text });
    showFeedback(answer);
    // the answer is in: restore the label, keep the box locked
    button.textContent = "Submit answer";
  } catch (error) {
    button.disabled = false;
    button.textContent = "Submit answer";
    input.readOnly = false;
    ctx.toast(error.message || "The answer did not go through.");
  }
}

function showFeedback(answer) {
  results.push({ correct: answer.correct, type: answer.kind });
  const last = index + 1 >= quiz.questions.length;
  const head = answer.correct
    ? "Correct"
    : answer.kind === "mcq" || answer.kind === "true_false"
      ? `Not quite — the answer is ${LETTERS[answer.correct_index]}`
      : "Not quite";

  const expected = answer.correct_answer
    ? `<p class="feedback__expected"><span>Expected answer</span> <bdi dir="auto">${esc(answer.correct_answer)}</bdi></p>`
    : "";

  $("feedback").innerHTML = `
    <div class="feedback__head ${answer.correct ? "is-good" : "is-bad"}">
      ${icon(answer.correct ? "check-circle" : "warn")}
      ${head}
    </div>
    ${answer.justification ? `<p class="feedback__text" dir="auto">${esc(answer.justification)}</p>` : ""}
    ${expected}
    <p class="feedback__text" dir="auto">${esc(answer.explanation)}</p>
    <figure class="cite">
      <blockquote class="cite__text" dir="auto">${esc(answer.quote)}</blockquote>
      <figcaption class="cite__meta">
        ${pageBadge(answer.page_kind, answer.page)}
        <bdi class="cite__src">${esc(answer.material)}</bdi>
      </figcaption>
    </figure>
    <div class="formrow">
      <button class="btn btn--primary" type="button" id="nextBtn">
        ${last ? "See the result" : "Next question"} ${icon("arrow")}
      </button>
      <span class="tagline">mastery ${Math.round(answer.mastery.current * 100)}%</span>
      <bdi class="tagline">${esc(answer.topic)}</bdi>
    </div>`;

  $("nextBtn").addEventListener("click", async () => {
    if (last) { await finish(); return; }
    index += 1;
    renderQuestion();
  });
}

/**
 * Open a stored quiz from History. Questions already answered are counted from
 * the score History showed, so the final result covers the whole quiz.
 */
async function resumeQuiz(preferredId, { quizId, answered = 0, correct = 0 }) {
  ctx.show("view-quiz");
  reset();
  try {
    quiz = await api.getQuiz(quizId);
  } catch (error) {
    ctx.toast(error.message || "The quiz could not be opened.");
    return;
  }
  subjectId = preferredId || quiz.subject_id;
  const done = Math.min(answered, quiz.questions.length);
  results = [
    ...Array.from({ length: Math.min(correct, done) }, () => ({ correct: true, type: "" })),
    ...Array.from({ length: Math.max(0, done - correct) }, () => ({ correct: false, type: "" })),
  ];
  index = done;
  $("quizStart").hidden = true;
  if (index >= quiz.questions.length) {
    await finish();
    return;
  }
  $("quizBody").hidden = false;
  renderQuestion();
}

async function finish() {
  const total = quiz.questions.length;
  const correct = results.filter((row) => row.correct).length;
  $("quizCard").hidden = true;
  $("quizBody").hidden = true;
  $("quizSummary").hidden = false;

  let mastery = [];
  try {
    mastery = await api.getMastery(subjectId || quiz.subject_id);
  } catch {
    mastery = [];
  }

  const rows = mastery.length
    ? mastery.map((row) => `
        <li class="mrow">
          <span class="mrow__name" dir="auto">${esc(row.topic)}</span>
          <span class="mbar"><span class="mfill" style="--fill:${row.value.toFixed(3)}"></span></span>
          <b class="mrow__val">${Math.round(row.value * 100)}%</b>
        </li>`).join("")
    : `<li class="mats__empty">No mastery recorded yet.</li>`;

  $("quizSummary").innerHTML = `
    <section class="card scorecard">
      <p class="scorecard__eyebrow">Quiz finished</p>
      <p class="scorecard__score">${correct} / ${total}</p>
      <p class="muted">${Math.round((correct / total) * 100)}% correct</p>
    </section>
    <section class="card" style="margin-top:18px">
      <div class="card__head">
        <h3 class="card__title">Topic mastery</h3>
        <span class="tagline">after this quiz</span>
      </div>
      <ul class="mlist">${rows}</ul>
    </section>
    <div class="formrow">
      <button class="btn btn--primary" type="button" id="againBtn">Another quiz</button>
      <button class="btn btn--soft" type="button" id="askFromQuiz">Ask about a topic</button>
    </div>`;

  $("againBtn").addEventListener("click", () => { reset(); startQuiz(); });
  $("askFromQuiz").addEventListener("click", () => ctx.askFor(subjectId || quiz.subject_id));
  ctx.refreshDashboard();
}

export async function openQuiz(preferredId, options = {}) {
  focus = options.focus || null;
  if (options.quizId) {
    await resumeQuiz(preferredId, options);
    return;
  }
  ctx.show("view-quiz");
  reset();
  const select = $("quizSubject");
  let subjects = [];
  try {
    subjects = await api.getSubjects();
  } catch (error) {
    ctx.toast(error.message || "The API did not answer.");
    return;
  }
  select.innerHTML = subjects
    .map((s) => `<option value="${s.id}" dir="auto">${esc(s.name)}</option>`)
    .join("");
  if (preferredId && subjects.some((s) => s.id === preferredId)) select.value = preferredId;
  select.disabled = !subjects.length;
  subjectId = select.value || null;
  $("quizStartBtn").disabled = !subjects.length;
  // With no subject there is nothing to generate from: say that, and offer the
  // one action that fixes it, instead of an empty picker and a dead button.
  $("quizStartForm").hidden = !subjects.length;
  $("quizEmpty").hidden = subjects.length > 0;
  $("quizSub").textContent = subjects.length
    ? "Questions come only from the material in the subject you pick below. The answer stays hidden until you submit."
    : "A quiz is written from one subject's own pages, so it needs a subject with material first.";
  if (focus && subjects.length) await startQuiz();
}

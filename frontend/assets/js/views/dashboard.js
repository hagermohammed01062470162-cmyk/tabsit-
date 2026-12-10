/**
 * dashboard.js — renders the dashboard from one payload.
 * Pure rendering: no fetching, no timers, no state. app.js owns those.
 *
 * Every figure on this screen is read from the API. When the API has nothing
 * to say yet, the card says that in words instead of showing a placeholder
 * number.
 */

import {
  esc, formatChip, formatShort, greetingForHour, isolate, relativeTime,
} from "../datetime.js";
import { countUp } from "../motion.js";

const icon = (id, cls = "ic") => `<svg class="${cls}" aria-hidden="true"><use href="#i-${id}" /></svg>`;
const SUBJECT_ICONS = { books: "books", dna: "dna", sigma: "sigma", book: "book", chart: "chart" };
const HAND = '<svg class="hand" aria-hidden="true"><use href="#i-hand" /></svg>';
const reduceMotion = () =>
  new URLSearchParams(location.search).has("static") ||
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/* ------------------------------------------------------------------ header */

export function renderGreeting(root, { user, date, isToday, now }) {
  const name = user.name;
  const when = new Date(now);
  const { text, emoji } = greetingForHour(when.getHours());
  root.greeting.innerHTML = `${esc(text)}, ${esc(name)} <span class="greeting__wave" aria-hidden="true">${HAND}</span>`;
  root.greetingSub.textContent = isToday
    ? "Here's where your learning stands today."
    : date < new Date(now).toISOString().slice(0, 10)
      ? `Looking back at ${formatChip(new Date(`${date}T00:00:00`))}.`
      : `Planning ahead for ${formatChip(new Date(`${date}T00:00:00`))}.`;
}

/* -------------------------------------------------------------------- hero */

export function renderHero(root, data) {
  const step = data.nextStep;
  const meta = root.heroMeta;
  // Arabic values are isolated inline (<bdi>) so the block keeps its alignment.
  if (!step) {
    root.heroEyebrow.textContent = data.subjectCount ? "You're all caught up" : "Start here";
    root.heroTitle.textContent = data.subjectCount
      ? "Nothing queued — pick a subject to keep going"
      : "Add your first subject to begin";
    meta.innerHTML = "";
    root.heroCta.innerHTML = `Browse subjects ${icon("arrow")}`;
    return;
  }
  root.heroEyebrow.textContent = "Your next step";
  root.heroTitle.innerHTML = isolate(step.title);
  meta.innerHTML = `
    <b><bdi dir="auto">${esc(step.subject)}</bdi></b>
    <span aria-hidden="true">·</span>
    <b>${esc(step.detail)}</b>`;
  root.heroCta.innerHTML = `${step.action === "quiz" ? "Start a quiz" : "Open the subject"} ${icon("arrow")}`;
}

/* -------------------------------------------------------------- today plan */

function planRow(item, index) {
  const iconId = item.action === "upload" ? "upload" : "book";
  return `
    <li class="tl" data-status="${index === 0 ? "next" : "upcoming"}">
      <div class="tl__rail"><span class="tl__node"></span></div>
      <span class="tl__time">${esc(item.when)}</span>
      <div class="tl__card">
        <span class="tl__icon">${icon(iconId)}</span>
        <div class="tl__text">
          <h3 dir="auto">${esc(item.subject)}</h3>
          <p dir="auto">${esc(item.title)} · ${esc(item.detail)}</p>
        </div>
        <div class="tl__end">
          <button class="btn btn--start" type="button" data-plan="${index}">
            ${icon(item.action === "upload" ? "upload" : "play")}${item.action === "upload" ? "Open" : "Quiz"}
          </button>
        </div>
      </div>
    </li>`;
}

export function renderPlan(root, data) {
  const items = data.plan.items || [];
  if (items.length) {
    countUp(root.tasksLeft, items.length, items.length === 1 ? " step" : " steps");
  } else {
    root.tasksLeft.textContent = "Nothing scheduled";
  }
  if (root.planNote) {
    root.planNote.textContent = items.length ? "built from your results" : "";
  }

  if (!items.length) {
    root.timeline.innerHTML = `<li class="empty">${icon("calendar")}<strong>Nothing planned for this day</strong><span>Add a subject and upload a PDF or a photo, and this fills in from your own results.</span></li>`;
    return;
  }

  root.timeline.innerHTML = items.map(planRow).join("");
}

/* ---------------------------------------------------------------- insights */

export function renderInsights(root, data) {
  const { mastery, review, recommendation, topicsCounted } = data.insights;
  const measured = mastery !== null && topicsCounted > 0;

  const numEl = root.masteryNum;
  const circle = root.donutValue;
  const C = 2 * Math.PI * 55;

  circle.style.strokeDasharray = `${C}`;
  circle.style.strokeDashoffset = `${C}`;
  requestAnimationFrame(() => {
    requestAnimationFrame(() => { circle.style.strokeDashoffset = `${C * (1 - (measured ? mastery : 0) / 100)}`; });
  });

  if (!measured) {
    numEl.textContent = "—";
  } else if (reduceMotion()) {
    numEl.textContent = `${mastery}%`;
  } else {
    const start = performance.now();
    const dur = 1150;
    const tick = (t) => {
      const p = Math.min(1, (t - start) / dur);
      const eased = 1 - Math.pow(1 - p, 3);
      numEl.textContent = `${Math.round(mastery * eased)}%`;
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  const subjectsWord = `${data.subjectCount} subject${data.subjectCount === 1 ? "" : "s"}`;
  root.donut.setAttribute("aria-label", measured ? `Overall mastery ${mastery}%` : "No mastery measured yet");
  root.masteryTip.textContent = measured
    ? `Overall mastery = the mean across the ${topicsCounted} topics you have answered, in ${subjectsWord}. A subject card shows the mean of that subject's own topics.`
    : "No topic has been quizzed yet, so there is no mastery to average. Take a quiz and this fills in.";

  root.masteryDelta.innerHTML = measured
    ? `<span>across ${topicsCounted} topic${topicsCounted === 1 ? "" : "s"}</span>`
    : `<span>no topics measured yet</span>`;

  root.reviewList.innerHTML = review.length
    ? review.map((t) => `<li class="review__item" title="${esc(t.name)} — ${t.mastery}% mastery"><span class="dot"></span><b>${isolate(t.name)}</b></li>`).join("")
    : measured
      ? `<li class="review__item"><span class="dot"></span><b>Nothing under 55% — keep going</b></li>`
      : `<li class="review__item"><span class="dot"></span><b>No topics measured yet</b></li>`;
  root.reviewBtn.disabled = !review.length;

  // The topic sits in its own slot above the sentence, never inside it.
  root.smartBody.innerHTML = recommendation.topic
    ? `<bdi class="smart-topic">${isolate(recommendation.topic)}</bdi><span>${esc(recommendation.text)}</span>`
    : esc(recommendation.text);
}

/* ---------------------------------------------------------------- subjects */

export function renderSubjects(root, subjects) {
  if (!subjects.length) {
    root.subjectGrid.innerHTML = `
      <div class="empty" style="grid-column:1/-1">
        ${icon("layers")}
        <strong>No subjects yet</strong>
        <span>Register a subject and its progress shows up here.</span>
      </div>`;
    return;
  }

  root.subjectGrid.innerHTML = subjects.map((s, i) => {
    const measured = s.progress !== null && s.progress !== undefined;
    return `
    <article class="subj" style="--i:${i}">
      <span class="subj__icon">${icon(SUBJECT_ICONS[s.icon] || "book")}</span>
      <div class="subj__body">
        <h3 class="subj__name" dir="auto">${esc(s.name)}</h3>
        <p class="subj__status">${esc(s.status)}</p>
        <div class="subj__meter">
          <div class="subj__bar" role="img" aria-label="${measured ? `Mastery ${s.progress}%` : "No mastery measured yet"}">
            <span class="subj__fill" data-progress="${measured ? s.progress : 0}"></span>
          </div>
          <span class="subj__pct">${measured ? `${s.progress}%` : "—"}</span>
        </div>
      </div>
    </article>`;
  }).join("");

  requestAnimationFrame(() => {
    root.subjectGrid.querySelectorAll(".subj__fill").forEach((el, i) => {
      const p = Number(el.dataset.progress) / 100;
      setTimeout(() => { el.style.transform = `scaleX(${p})`; }, reduceMotion() ? 0 : 120 + i * 90);
    });
  });
}

/* ---------------------------------------------------------------- activity */

export function renderActivity(root, items) {
  if (!items.length) {
    root.activityList.innerHTML = `
      <div class="empty" style="grid-column:1/-1">
        ${icon("history")}
        <strong>No activity yet</strong>
        <span>Ask a question or take a quiz and it lands here.</span>
      </div>`;
    return;
  }
  root.activityList.innerHTML = items.map((a) => `
    <div class="act ${a.type === "ask" ? "act--ask" : ""}">
      <span class="act__icon">${icon(a.type === "ask" ? "chat" : "check")}</span>
      <span class="act__text"><bdi>${esc(a.text)}</bdi></span>
      <span class="act__time">${esc(relativeTime(a.at))}</span>
      ${a.action ? `<button class="btn btn--soft" type="button">${esc(a.action)} ${icon("arrow")}</button>` : ""}
    </div>`).join("");
}

/* ----------------------------------------------------------- notifications */

export function renderNotifications(root, data) {
  const { unread, items } = data.notifications;
  root.bellDot.hidden = unread === 0;
  root.bellBtn.setAttribute("aria-label", unread ? `Notifications, ${unread} unread` : "Notifications");
  root.notifList.innerHTML = items.length
    ? items.map((n) => `
      <li class="notif__item">
        ${icon("bell")}
        <span>${esc(n.text)}<small>${esc(relativeTime(new Date(Date.now() - n.minutesAgo * 60000).toISOString()))}</small></span>
      </li>`).join("")
    : `<li class="notif__item">${icon("bell")}<span>Nothing new right now.<small>You're up to date.</small></span></li>`;
}

/* -------------------------------------------------------------------- all */

export function renderDashboard(root, data) {
  renderGreeting(root, data);
  renderHero(root, data);
  renderPlan(root, data);
  renderInsights(root, data);
  renderNotifications(root, data);
}

export function renderDateChip(root, date) {
  root.dateChipLabel.textContent = formatChip(date);
  root.dateChip.setAttribute("title", formatShort(date));
}

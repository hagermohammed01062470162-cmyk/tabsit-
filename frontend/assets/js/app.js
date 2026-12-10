/**
 * app.js — bootstrap, screen switching and every DOM listener.
 * Data always comes from api.js; this file never talks to a server itself.
 */

import api from "./api.js";
import {
  esc, formatMonth, fromISODate, greetingForHour, toISODate,
} from "./datetime.js";
import {
  renderActivity, renderDashboard, renderDateChip, renderSubjects,
} from "./views/dashboard.js";
import { initSubjects, openSubject, openSubjects } from "./views/subjects.js";
import { initAsk, openAsk } from "./views/ask.js";
import { initQuiz, openQuiz } from "./views/quiz.js";
import { initHistory, openHistory } from "./views/history.js";
import { initProfile, openProfile } from "./views/profile.js";
import { applyStoredTheme, initSettings, openSettings } from "./views/settings.js";
import { initPlanner, openPlanner } from "./views/planner.js";
import { initTutor, openTutor } from "./views/tutor.js";

/* ------------------------------------------------------------------ refs */

const $ = (id) => document.getElementById(id);
const el = {
  screenAuth: $("screen-auth"),
  screenApp: $("screen-app"),
  authForm: $("authForm"),
  nameInput: $("nameInput"),
  emailInput: $("emailInput"),
  passwordInput: $("passwordInput"),
  nameField: $("nameField"),
  nameErr: $("nameErr"),
  emailErr: $("emailErr"),
  passwordErr: $("passwordErr"),
  authErr: $("authErr"),
  authTitle: $("authTitle"),
  authSub: $("authSub"),
  authSubmit: $("authSubmit"),
  authSwitch: $("authSwitch"),
  authModeToggle: $("authModeToggle"),

  greeting: $("greeting"),
  greetingSub: $("greetingSub"),
  heroEyebrow: $("heroEyebrow"),
  heroTitle: $("heroTitle"),
  heroMeta: $("heroMeta"),
  heroCta: $("heroCta"),
  timeline: $("timeline"),
  tasksLeft: $("tasksLeft"),
  masteryNum: $("masteryNum"),
  masteryTip: $("masteryTip"),
  masteryDelta: $("masteryDelta"),
  donut: $("donut"),
  donutValue: $("donutValue"),
  reviewList: $("reviewList"),
  reviewBtn: $("reviewBtn"),
  smartBody: $("smartBody"),
  planNote: $("planNote"),
  subjectsLink: $("subjectsLink"),
  historyLink: $("historyLink"),
  tasksLeftBtn: $("tasksLeftBtn"),
  subjectGrid: $("subjectGrid"),
  activityList: $("activityList"),
  bellBtn: $("bellBtn"),
  bellDot: $("bellDot"),
  notifPop: $("notifPop"),
  notifList: $("notifList"),
  dateChip: $("dateChip"),
  dateChipLabel: $("dateChipLabel"),
  calPop: $("calPop"),
  calMonth: $("calMonth"),
  calGrid: $("calGrid"),
  calPrev: $("calPrev"),
  calNext: $("calNext"),
  calToday: $("calToday"),
  userBtn: $("userBtn"),
  userMenu: $("userMenu"),
  userName: $("userName"),
  avatar: $("avatar"),
  signOutBtn: $("signOutBtn"),
  resetBtn: $("resetBtn"),
  nav: $("nav"),
  navPill: $("navPill"),
  sidebar: $("sidebar"),
  scrim: $("scrim"),
  menuBtn: $("menuBtn"),
  toast: $("toast"),
};

const state = {
  session: null,
  /** "signup" creates an account, "signin" returns to one. */
  authMode: "signup",
  date: toISODate(),
  data: null,
  calCursor: null,
};

const HAND = '<svg class="hand" aria-hidden="true"><use href="#i-hand" /></svg>';

/* ------------------------------------------------------------------ utils */

let toastTimer = null;
function toast(message) {
  el.toast.textContent = message;
  el.toast.hidden = false;
  requestAnimationFrame(() => el.toast.classList.add("is-visible"));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.toast.classList.remove("is-visible");
    setTimeout(() => { el.toast.hidden = true; }, 260);
  }, 2600);
}

function closeAllPopovers(except) {
  [[el.notifPop, el.bellBtn], [el.calPop, el.dateChip], [el.userMenu, el.userBtn]].forEach(([pop, btn]) => {
    if (pop === except) return;
    pop.hidden = true;
    pop.classList.remove("is-open");
    btn.setAttribute("aria-expanded", "false");
  });
}

function togglePopover(pop, btn) {
  const open = pop.hidden;
  closeAllPopovers(pop);
  pop.hidden = !open;
  pop.classList.toggle("is-open", open);
  btn.setAttribute("aria-expanded", String(open));
}

/* --------------------------------------------------------- screen switching */

function showScreen(id) {
  const next = $(id);
  const current = document.querySelector(".screen.is-active");
  if (current === next) return;

  if (current) {
    current.classList.remove("is-active");
    current.style.opacity = "0";
    current.style.transform = "translateY(-8px)";
    setTimeout(() => {
      current.hidden = true;
      current.style.opacity = "";
      current.style.transform = "";
    }, 300);
  }

  next.hidden = false;
  next.style.opacity = "0";
  next.style.transform = "translateY(8px)";
  next.classList.add("is-active");
  requestAnimationFrame(() => requestAnimationFrame(() => {
    next.style.opacity = "";
    next.style.transform = "";
  }));
}

/* ------------------------------------------------------------------ nav */

function movePill(item) {
  el.navPill.style.transform = `translateY(${item.offsetTop}px)`;
  el.navPill.style.height = `${item.offsetHeight}px`;
}

function setActiveNav(item) {
  el.nav.querySelectorAll(".nav__item").forEach((b) => b.classList.toggle("is-active", b === item));
  movePill(item);
}

/* ---------------------------------------------------------------- render */

async function loadDashboard(dateISO) {
  const data = await api.getDashboard({ date: dateISO });
  state.data = data;
  state.date = data.date;
  renderDashboard(el, data);
  // The payload already carries the subject cards and the activity feed, so
  // the dashboard renders from one round of API calls.
  renderSubjects(el, data.subjects);
  renderActivity(el, data.activity);
  renderDateChip(el, fromISODate(data.date));
}

async function goToDate(iso) {
  await loadDashboard(iso);
  state.calCursor = fromISODate(iso);
  renderCalendar();
}

/* --------------------------------------------------------------- calendar */

function renderCalendar() {
  const cursor = state.calCursor || new Date();
  el.calMonth.textContent = formatMonth(cursor);

  const first = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
  const offset = (first.getDay() + 6) % 7; // Monday-first grid
  const start = new Date(first);
  start.setDate(1 - offset);

  const todayISO = toISODate();
  const cells = [];
  for (let i = 0; i < 42; i += 1) {
    const d = new Date(start);
    d.setDate(start.getDate() + i);
    const iso = toISODate(d);
    const classes = ["cal__day"];
    if (d.getMonth() !== cursor.getMonth()) classes.push("is-muted");
    if (iso === todayISO) classes.push("is-today");
    if (iso === state.date) classes.push("is-selected");
    cells.push(`<button type="button" class="${classes.join(" ")}" data-date="${iso}" aria-label="${esc(d.toDateString())}">${d.getDate()}</button>`);
  }
  el.calGrid.innerHTML = cells.join("");
}

/* ------------------------------------------------------------ registration */

function setFieldError(input, node, message) {
  node.textContent = message || "";
  node.hidden = !message;
  input.setAttribute("aria-invalid", message ? "true" : "false");
}

function validateAuth() {
  const name = el.nameInput.value.trim();
  const email = el.emailInput.value.trim();
  const password = el.passwordInput.value;
  let ok = true;
  let firstBad = null;

  const fail = (input, node, message) => {
    setFieldError(input, node, message);
    if (!firstBad) firstBad = input;
    ok = false;
  };

  if (state.authMode === "signup" && name.length < 2) {
    fail(el.nameInput, el.nameErr, "Please use at least two characters.");
  } else setFieldError(el.nameInput, el.nameErr, "");

  if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) {
    fail(el.emailInput, el.emailErr, "That email doesn't look complete.");
  } else setFieldError(el.emailInput, el.emailErr, "");

  if (password.length < 8) {
    fail(el.passwordInput, el.passwordErr, "Use at least 8 characters.");
  } else setFieldError(el.passwordInput, el.passwordErr, "");

  if (!ok && firstBad) firstBad.focus();
  return ok;
}

/** One form, two jobs: create an account, or come back to one. */
function setAuthMode(mode) {
  state.authMode = mode;
  const signup = mode === "signup";
  el.nameField.hidden = !signup;
  el.authTitle.textContent = signup ? "Create your account" : "Welcome back";
  el.authSub.textContent = signup
    ? "Your name, an email and a password. Your material, quizzes and plan belong to this account only."
    : "Sign in to your own material, quizzes and study plan.";
  el.authSubmit.firstChild.textContent = signup ? "Start studying " : "Sign in ";
  el.authSwitch.firstChild.textContent = signup ? "Already have an account? " : "New here? ";
  el.authModeToggle.textContent = signup ? "Sign in" : "Create an account";
  el.passwordInput.setAttribute("autocomplete", signup ? "new-password" : "current-password");
  setFieldError(el.nameInput, el.nameErr, "");
  setFieldError(el.emailInput, el.emailErr, "");
  setFieldError(el.passwordInput, el.passwordErr, "");
  el.authErr.textContent = "";
  el.authErr.hidden = true;
}

async function handleAuth(event) {
  event.preventDefault();
  el.authErr.textContent = "";
  el.authErr.hidden = true;
  if (!validateAuth()) return;

  const credentials = {
    name: el.nameInput.value.trim(),
    email: el.emailInput.value.trim(),
    password: el.passwordInput.value,
  };

  el.authSubmit.disabled = true;
  try {
    const session = state.authMode === "signup"
      ? await api.signUp(credentials)
      : await api.signIn(credentials);
    state.session = session;
    el.passwordInput.value = "";
    await enterApp();
  } catch (error) {
    // The API answers in the product's own voice; show that sentence, and point
    // at the field that usually explains it.
    el.authErr.textContent = error.message || "Could not sign you in.";
    el.authErr.hidden = false;
    if (error.status === 409) {
      setFieldError(el.emailInput, el.emailErr, "That email already has an account. Sign in instead.");
    } else if (error.status === 401) {
      setFieldError(el.passwordInput, el.passwordErr, "Check the password and try again.");
    }
  } finally {
    el.authSubmit.disabled = false;
  }
}

/* ------------------------------------------------------------- app session */

async function enterApp() {
  el.userName.textContent = state.session.name;
  showView(null);
  el.avatar.dataset.initial = state.session.name.trim().charAt(0).toUpperCase();
  await applyStoredTheme();
  showScreen("screen-app");
  await loadDashboard(state.date);
  state.calCursor = fromISODate(state.date);
  renderCalendar();
  const active = el.nav.querySelector(".nav__item.is-active") || el.nav.querySelector(".nav__item");
  movePill(active);
}

/** ?view=history opens one screen directly, for links and for screenshots. */
async function openNamedView(name) {
  if (!name) return;
  const item = el.nav.querySelector(`[data-nav="${name}"]`);
  if (item) setActiveNav(item);
  if (name === "subjects") await openSubjects();
  else if (name === "planner") await openPlanner();
  else if (name === "tutor") await openTutor();
  else if (name === "ask") await openAsk();
  else if (name === "quiz") await openQuiz();
  else if (name === "history") await openHistory();
  else if (name === "profile") await openProfile();
}

async function boot() {
  if (new URLSearchParams(location.search).has("static")) document.documentElement.classList.add("is-static");
  setAuthMode("signup");
  try {
    state.session = await api.getSession();
  } catch (error) {
    // The page is served by the same process as the API, so this only happens
    // when the API itself is unreachable. Say so instead of showing a form that
    // cannot work.
    state.session = null;
    el.authErr.textContent = `The API did not answer: ${error.message}`;
    el.authErr.hidden = false;
  }

  if (state.session) {
    await enterApp();
    await openNamedView(new URLSearchParams(location.search).get("view"));
  } else {
    showScreen("screen-auth");
    el.nameInput.focus({ preventScroll: true });
  }
}

/* ------------------------------------------------------------------ clock */

function startClock() {
  setInterval(async () => {
    if (el.screenApp.hidden || !state.data) return;
    const now = new Date();
    const todayISO = toISODate(now);

    // Midnight rollover: if we were showing "today" and the day changed, follow it.
    if (state.date !== todayISO && state.data.isToday) {
      await goToDate(todayISO);
      return;
    }
    // Keep the greeting and the live "now" marker honest.
    const { text, emoji } = greetingForHour(now.getHours());
    const name = state.session?.name || "";
    el.greeting.innerHTML = `${esc(text)}, ${esc(name)} <span class="greeting__wave" aria-hidden="true">${HAND}</span>`;
    if (state.data.isToday) await loadDashboard(state.date);
  }, 30000);
}

/* ---------------------------------------------------------------- events */

el.authForm.addEventListener("submit", handleAuth);
el.authModeToggle.addEventListener("click", () => {
  setAuthMode(state.authMode === "signup" ? "signin" : "signup");
  (state.authMode === "signup" ? el.nameInput : el.emailInput).focus({ preventScroll: true });
});
[el.nameInput, el.emailInput].forEach((input) => {
  input.addEventListener("input", () => {
    if (input.getAttribute("aria-invalid") === "true") setFieldError(input, input === el.nameInput ? el.nameErr : el.emailErr, "");
  });
});

el.dateChip.addEventListener("click", (e) => {
  e.stopPropagation();
  state.calCursor = fromISODate(state.date);
  renderCalendar();
  togglePopover(el.calPop, el.dateChip);
});

el.bellBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  togglePopover(el.notifPop, el.bellBtn);
});

el.userBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  togglePopover(el.userMenu, el.userBtn);
});

el.calPrev.addEventListener("click", () => {
  const d = state.calCursor || new Date();
  state.calCursor = new Date(d.getFullYear(), d.getMonth() - 1, 1);
  renderCalendar();
});
el.calNext.addEventListener("click", () => {
  const d = state.calCursor || new Date();
  state.calCursor = new Date(d.getFullYear(), d.getMonth() + 1, 1);
  renderCalendar();
});
el.calToday.addEventListener("click", async () => {
  await goToDate(toISODate());
  closeAllPopovers();
});
el.calGrid.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-date]");
  if (!btn) return;
  await goToDate(btn.dataset.date);
  closeAllPopovers();
});

/* ------------------------------------------------------------- app views */

const VIEWS = [
  "view-subjects", "view-subject", "view-planner", "view-tutor",
  "view-ask", "view-quiz", "view-history", "view-profile", "view-settings",
];

const NAV_LABEL = {
  home: "Home",
  subjects: "My Subjects",
  planner: "Study Planner",
  tutor: "AI Tutor",
  ask: "Ask Tabsit",
  quiz: "Quiz",
  profile: "Learning Profile",
  history: "History",
  settings: "Settings",
};

/** Show one of the app views, or null for the dashboard itself. */
function showView(viewId) {
  const main = $("main");
  VIEWS.forEach((id) => {
    const node = $(id);
    if (node) node.hidden = id !== viewId;
  });
  main.classList.toggle("is-view", Boolean(viewId));
  if (viewId) window.scrollTo({ top: 0, behavior: "smooth" });
}

/** The plan row / hero button that acts on one real recommendation. */
async function runPlanItem(item) {
  if (!item) { await openSubjects(); return; }
  if (item.action === "quiz") { await openQuiz(item.subjectId); return; }
  await openSubject(item.subjectId);
}

async function goToNav(nav) {
  if (nav === "home") { showView(null); return; }
  if (nav === "subjects") { await openSubjects(); return; }
  if (nav === "planner") { await openPlanner(); return; }
  if (nav === "tutor") { await openTutor(); return; }
  if (nav === "ask") { await openAsk(); return; }
  if (nav === "quiz") { await openQuiz(); return; }
  if (nav === "history") { await openHistory(); return; }
  if (nav === "profile") { await openProfile(); return; }
  if (nav === "settings") { await openSettings(); return; }
  toast(`${NAV_LABEL[nav] || nav} is not connected to your data yet — Home, Subjects, Ask, Quiz, History and Learning Profile are.`);
}

el.nav.addEventListener("click", async (e) => {
  const item = e.target.closest(".nav__item");
  if (!item) return;
  setActiveNav(item);
  await goToNav(item.dataset.nav);
});

el.menuBtn.addEventListener("click", () => {
  el.sidebar.classList.add("is-open");
  el.scrim.hidden = false;
});
el.scrim.addEventListener("click", () => {
  el.sidebar.classList.remove("is-open");
  el.scrim.hidden = true;
});

el.signOutBtn.addEventListener("click", async () => {
  await api.signOut();
  state.session = null;
  state.data = null;
  closeAllPopovers();
  showScreen("screen-auth");
  toast("Signed out. Your subjects and results are still here.");
});

el.resetBtn.addEventListener("click", async () => {
  closeAllPopovers();
  showView(null);
  setActiveNav(el.nav.querySelector('[data-nav="home"]'));
  await loadDashboard(toISODate());
  toast("Back to today.");
});

el.heroCta.addEventListener("click", async () => {
  const item = state.data && state.data.plan.items[0];
  setActiveNav(el.nav.querySelector(item && item.action === "quiz" ? '[data-nav="quiz"]' : '[data-nav="subjects"]'));
  await runPlanItem(item);
});

el.timeline.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-plan]");
  if (!button || !state.data) return;
  const item = state.data.plan.items[Number(button.dataset.plan)];
  setActiveNav(el.nav.querySelector(item && item.action === "quiz" ? '[data-nav="quiz"]' : '[data-nav="subjects"]'));
  await runPlanItem(item);
});

el.reviewBtn.addEventListener("click", async () => {
  const weakest = state.data && state.data.insights.review[0];
  if (!weakest) return;
  setActiveNav(el.nav.querySelector('[data-nav="quiz"]'));
  await openQuiz(weakest.subjectId);
});

el.subjectsLink.addEventListener("click", async (event) => {
  event.preventDefault();
  setActiveNav(el.nav.querySelector('[data-nav="subjects"]'));
  await openSubjects();
});

el.historyLink.addEventListener("click", async (event) => {
  event.preventDefault();
  setActiveNav(el.nav.querySelector('[data-nav="history"]'));
  await openHistory();
});

el.tasksLeftBtn.addEventListener("click", async () => {
  setActiveNav(el.nav.querySelector('[data-nav="planner"]'));
  await openPlanner();
});

document.addEventListener("click", (e) => {
  if (!e.target.closest(".pop-wrap") && !e.target.closest("#userChip")) closeAllPopovers();
  const link = e.target.closest("[data-noop]");
  if (link) e.preventDefault();
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    closeAllPopovers();
    el.sidebar.classList.remove("is-open");
    el.scrim.hidden = true;
  }
});

window.addEventListener("resize", () => {
  const active = el.nav.querySelector(".nav__item.is-active");
  if (active) movePill(active);
});

/* ------------------------------------------------------------------ start */

const viewCtx = {
  show: showView,
  toast,
  refreshDashboard: () => loadDashboard(state.date),
  askFor: async (subjectId) => { showView("view-ask"); await openAsk(subjectId); },
  quizFor: async (subjectId, options) => { showView("view-quiz"); await openQuiz(subjectId, options); },
  showSubjects: async () => { showView("view-subjects"); await openSubjects(); },
  showHistory: async () => { showView("view-history"); await openHistory(); },
  showProfile: async () => { showView("view-profile"); await openProfile(); },
  tutorFor: async (subjectId) => { showView("view-tutor"); await openTutor(subjectId); },
  // After the account is deleted: nothing of it is left, so start at sign-up.
  signedOut: async (message) => {
    state.session = null;
    state.data = null;
    closeAllPopovers();
    setAuthMode("signup");
    showScreen("screen-auth");
    toast(message);
  },
};
initSubjects(viewCtx);
initPlanner(viewCtx);
initTutor(viewCtx);
initAsk(viewCtx);
initQuiz(viewCtx);
initHistory(viewCtx);
initProfile(viewCtx);
initSettings(viewCtx);

boot();
startClock();

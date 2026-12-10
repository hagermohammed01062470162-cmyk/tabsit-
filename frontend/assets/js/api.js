/**
 * api.js — the one seam between this frontend and the backend.
 *
 * Nothing else in the app fetches data. API_BASE is empty because the FastAPI
 * process serves this page and the API from the same origin, so there is no
 * host and no CORS. Set it when the frontend is hosted somewhere else.
 *
 * Every value the screens show comes from one of these calls. Nothing is
 * seeded in the frontend: when the API has nothing, the views say so.
 */

import { toISODate } from "./datetime.js";

export const API_BASE = "";

/* ---------------------------------------------------------------- session */
//
// The session itself is an HttpOnly cookie the browser sends on its own, so this
// file never reads or stores it: there is nothing here for a page script to
// leak. What it keeps in memory is who the cookie belongs to, filled from the
// API on sign-up, sign-in and boot, and dropped on sign-out.

let currentSession = null;

/* ------------------------------------------------------------ real backend */

async function httpError(res, path, options) {
  let detail = "";
  try {
    const body = await res.json();
    detail = body.detail || body.code || "";
  } catch {
    /* the body was not JSON */
  }
  const error = new Error(detail || `${options.method || "GET"} ${path} failed: ${res.status}`);
  error.status = res.status;
  error.detail = detail;
  return error;
}

async function request(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    // A list that was just changed by a POST must never come back from the
    // browser cache: the screens re-read after every change, and a cached copy
    // is what makes an upload look like it did not land.
    cache: "no-store",
    ...options,
  });
  if (!res.ok) throw await httpError(res, path, options);
  return res.status === 204 ? null : res.json();
}

const SUBJECT_ICONS = ["books", "dna", "sigma", "book", "chart"];

/**
 * A subject card icon, picked from the name so it stays put across reloads,
 * and moved on to the next free one when two names hash to the same icon.
 */
function iconFor(name, used) {
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.codePointAt(0)) % 100000;
  const start = hash % SUBJECT_ICONS.length;
  for (let step = 0; step < SUBJECT_ICONS.length; step += 1) {
    const candidate = SUBJECT_ICONS[(start + step) % SUBJECT_ICONS.length];
    if (!used || !used.has(candidate)) {
      if (used) used.add(candidate);
      return candidate;
    }
  }
  return SUBJECT_ICONS[start];
}

/* ------------------------------------------------------------- computation */

/**
 * A subject card. The file and passage counts come straight from the API; the
 * percentage is the mean mastery of that subject's own topics, and it is null
 * (not 0) while no topic has been quizzed — an unmeasured subject is not a
 * subject at 0%.
 */
function subjectCard(subject, mastery, usedIcons) {
  const mean = mastery.length
    ? mastery.reduce((sum, row) => sum + row.value, 0) / mastery.length
    : null;
  const status = subject.material_count
    ? `${subject.material_count} file${subject.material_count === 1 ? "" : "s"} · ${subject.chunk_count} passage${subject.chunk_count === 1 ? "" : "s"}`
    : "No material yet";
  return {
    id: subject.id,
    name: subject.name,
    icon: iconFor(subject.name, usedIcons),
    status,
    progress: mean === null ? null : Math.round(mean * 100),
    topicsMeasured: mastery.length,
  };
}

/**
 * Today's plan, built only from what the student has actually done:
 *
 *  1. the weakest topics the student has already answered, weakest first;
 *  2. then subjects with material but no answers yet — a first quiz;
 *  3. then subjects with no material at all — an upload.
 *
 * There is no stored timetable, so there are no invented clock times and no
 * invented durations: the rows are ordered "Now / Next / Then" and each one
 * carries the real number behind it (mastery %, answers, files).
 */
function buildPlan(subjects, topics) {
  const items = [];
  const covered = new Set();

  const answered = topics
    .filter((t) => t.attempts > 0)
    .sort((a, b) => a.mastery - b.mastery);
  for (const topic of answered) {
    if (items.length >= 3) break;
    items.push({
      id: `topic:${topic.id}`,
      subject: topic.subject,
      subjectId: topic.subjectId,
      title: topic.name,
      detail: `${Math.round(topic.mastery * 100)}% mastery · ${topic.attempts} answer${topic.attempts === 1 ? "" : "s"}`,
      action: "quiz",
    });
    covered.add(topic.subjectId);
  }

  for (const subject of subjects) {
    if (items.length >= 3) break;
    if (subject.material_count > 0) {
      items.push({
        id: `first:${subject.id}`,
        subject: subject.name,
        subjectId: subject.id,
        title: "First quiz in this subject",
        detail: `${subject.material_count} file${subject.material_count === 1 ? "" : "s"} uploaded · no answers yet`,
        action: "quiz",
      });
    } else {
      items.push({
        id: `upload:${subject.id}`,
        subject: subject.name,
        subjectId: subject.id,
        title: "Upload a PDF or a photo",
        detail: "no material yet",
        action: "upload",
      });
    }
    covered.add(subject.id);
  }

  const WHEN = ["Now", "Next", "Then"];
  items.forEach((item, i) => { item.when = WHEN[i] || `Step ${i + 1}`; });
  return { items, total: items.length };
}

/* -------------------------------------------------------------------- api */

export const api = {
  /** Create the account and start a session. */
  async signUp({ name, email, password }) {
    currentSession = await request("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify({ name, email, password }),
    });
    return currentSession;
  },

  /** Sign an existing account in and start a session. */
  async signIn({ email, password }) {
    currentSession = await request("/api/auth/signin", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    return currentSession;
  },

  /** The signed-in student, or null when there is no usable session. */
  async getSession() {
    try {
      currentSession = await request("/api/auth/me");
    } catch (error) {
      if (error.status !== 401) throw error;
      currentSession = null;
    }
    return currentSession;
  },

  async signOut() {
    await request("/api/auth/signout", { method: "POST" });
    currentSession = null;
  },

  /**
   * Everything the dashboard shows for one day.
   * @param {{ date?: string }} [options] "YYYY-MM-DD"; defaults to the active day.
   */
  async getDashboard({ date } = {}) {
    const now = new Date();
    const day = date || toISODate(now);
    return realDashboard(day, now);
  },

  /** Subject cards for the "Your Subjects" row. */
  async getSubjects() {
    const subjects = await request("/api/subjects");
    const mastery = await Promise.all(subjects.map((s) => api.getMastery(s.id).catch(() => [])));
    const used = new Set();
    return subjects.map((s, i) => subjectCard(s, mastery[i] || [], used));
  },

  /** What was answered per day in one subject: [{date, answered, correct, accuracy}]. */
  async getMasteryHistory(subjectId, days = 90) {
    return request(`/api/subjects/${encodeURIComponent(subjectId)}/mastery/history?days=${encodeURIComponent(days)}`);
  },

  /** Forget mastery for one topic, or the whole subject when ``topic`` is null. */
  async resetMastery(subjectId, topic = null) {
    return request(`/api/subjects/${encodeURIComponent(subjectId)}/mastery/reset`, {
      method: "POST",
      body: JSON.stringify({ topic }),
    });
  },

  /** Recent activity feed, newest first, optionally searched and filtered. */
  async getActivity(limit = 8, { q = "", kind = "", subjectId = "", since = "", until = "" } = {}) {
    const params = new URLSearchParams({ limit: String(limit) });
    if (q) params.set("q", q);
    if (kind) params.set("kind", kind);
    if (subjectId) params.set("subject_id", subjectId);
    if (since) params.set("since", since);
    if (until) params.set("until", until);
    return request(`/api/activity?${params.toString()}`);
  },

  /** One history line with what it showed then. */
  async getActivityItem(eventId) {
    return request(`/api/activity/${encodeURIComponent(eventId)}`);
  },

  /** Remove one history line; the quiz or file behind it stays. */
  async deleteActivityItem(eventId) {
    return request(`/api/activity/${encodeURIComponent(eventId)}`, { method: "DELETE" });
  },

  /** Change the day the dashboard is showing. Returns the new payload. */
  async setActiveDate(iso) {
    return api.getDashboard({ date: iso });
  },

  /* ---------------------------------------------------------- subjects --- */

  async createSubject(name) {
    return request("/api/subjects", { method: "POST", body: JSON.stringify({ name }) });
  },

  async deleteSubject(subjectId) {
    return request(`/api/subjects/${encodeURIComponent(subjectId)}`, { method: "DELETE" });
  },

  async getMaterials(subjectId) {
    return request(`/api/subjects/${encodeURIComponent(subjectId)}/materials`);
  },

  /** Multipart upload: the browser sets the boundary, so no JSON header here. */
  /** Liveness and the public limits, such as the per-file upload cap. */
  async health() {
    return request("/health");
  },

  async uploadMaterial(subjectId, file, vision) {
    const body = new FormData();
    body.append("file", file);
    if (vision) body.append("vision", vision);
    const path = `/api/subjects/${encodeURIComponent(subjectId)}/materials`;
    const res = await fetch(`${API_BASE}${path}`, { method: "POST", body });
    if (!res.ok) throw await httpError(res, path, { method: "POST" });
    return res.json();
  },

  /** A zip, or several files, in one request: {created: [...], skipped: [...]}. */
  async uploadBatch(subjectId, files, vision) {
    const body = new FormData();
    for (const file of files) body.append("files", file);
    if (vision) body.append("vision", vision);
    const path = `/api/subjects/${encodeURIComponent(subjectId)}/materials/batch`;
    const res = await fetch(`${API_BASE}${path}`, { method: "POST", body });
    if (!res.ok) throw await httpError(res, path, { method: "POST" });
    return res.json();
  },

  /** Fetch a public page into the subject. Local addresses are refused by the API. */
  async importUrl(subjectId, url) {
    return request(`/api/subjects/${encodeURIComponent(subjectId)}/materials/url`, {
      method: "POST",
      body: JSON.stringify({ url }),
    });
  },

  async deleteMaterial(materialId) {
    return request(`/api/materials/${encodeURIComponent(materialId)}`, { method: "DELETE" });
  },

  /* --------------------------------------------------------------- ask --- */

  async ask(subjectId, question) {
    return request("/api/ask", {
      method: "POST",
      body: JSON.stringify({ subject_id: subjectId, question }),
    });
  },

  /** The same question in every subject: one answer or refusal per subject. */
  async askAll(question) {
    return request("/api/ask/all", { method: "POST", body: JSON.stringify({ question }) });
  },

  /**
   * The explicit outside-your-material answer. A different endpoint on purpose:
   * the response has sources, not pages, and must never be read as grounded.
   */
  async askExternal(subjectId, question) {
    return request("/api/ask/external", {
      method: "POST",
      body: JSON.stringify({ subject_id: subjectId, question }),
    });
  },

  /* -------------------------------------------------------------- quiz --- */

  /** ``focus`` is one part of a topic: every question is about it. */
  async createQuiz(subjectId, count, focus) {
    const body = {};
    if (count) body.count = count;
    if (focus) body.focus = focus;
    return request(`/api/subjects/${encodeURIComponent(subjectId)}/quiz`, {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  async getQuiz(quizId) {
    return request(`/api/quiz/${encodeURIComponent(quizId)}`);
  },

  /** Choice types send a chosen index, text types send the written answer. */
  async answerQuiz(quizId, questionId, { chosenIndex = null, answerText = null } = {}) {
    const body = { question_id: questionId };
    if (chosenIndex !== null) body.chosen_index = chosenIndex;
    if (answerText !== null) body.answer_text = answerText;
    return request(`/api/quiz/${encodeURIComponent(quizId)}/answer`, {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  async getMastery(subjectId) {
    return request(`/api/subjects/${encodeURIComponent(subjectId)}/mastery`);
  },

  /* ----------------------------------------------------------- planner --- */

  /** Tasks, exams, availability, preferences, the approved schedule and any proposal. */
  async getPlanner() {
    return request("/api/planner");
  },

  /** Build a proposal. It is not the schedule until it is approved. */
  async proposePlan() {
    return request("/api/planner/propose", { method: "POST", body: JSON.stringify({}) });
  },

  /** Approve the pending proposal; it becomes the active schedule. */
  async approvePlan(proposalId) {
    return request("/api/planner/approve", {
      method: "POST",
      body: JSON.stringify(proposalId ? { proposal_id: proposalId } : {}),
    });
  },

  /** Keep one item of a time conflict; the other is left out of the rebuilt proposal. */
  async resolvePlanConflict(proposalId, conflictId, keepItemId) {
    return request("/api/planner/resolve", {
      method: "POST",
      body: JSON.stringify({ proposal_id: proposalId, conflict_id: conflictId, keep_item_id: keepItemId }),
    });
  },

  /** Move one approved session. A refusal carries the Arabic reason. */
  async movePlannerSession(sessionId, start) {
    return request("/api/planner/sessions/move", {
      method: "POST",
      body: JSON.stringify({ session_id: sessionId, start }),
    });
  },

  /** Drop the pending proposal. The approved schedule is untouched. */
  async rejectPlan(proposalId) {
    return request("/api/planner/reject", {
      method: "POST",
      body: JSON.stringify(proposalId ? { proposal_id: proposalId } : {}),
    });
  },

  async addPlannerTask({ title, deadline, duration_minutes, priority = "medium" }) {
    return request("/api/planner/tasks", {
      method: "POST",
      body: JSON.stringify({ title, deadline, duration_minutes, priority }),
    });
  },

  async addPlannerExam({ title, exam_at, preparation_minutes, topics = [] }) {
    return request("/api/planner/exams", {
      method: "POST",
      body: JSON.stringify({ title, exam_at, preparation_minutes, topics }),
    });
  },

  /** weekday name -> [{start, end}] in HH:MM. Overlaps are refused by the API. */
  async setPlannerPreferences(preferences) {
    return request("/api/planner/preferences", {
      method: "PUT",
      body: JSON.stringify(preferences),
    });
  },

  async setPlannerAvailability(weekly) {
    return request("/api/planner/availability", {
      method: "PUT",
      body: JSON.stringify({ weekly }),
    });
  },

  /** Mark a task or a scheduled session done. */
  async completePlannerItem(itemId) {
    return request("/api/planner/completions", {
      method: "POST",
      body: JSON.stringify({ item_id: itemId }),
    });
  },

  /* ------------------------------------------------------------- tutor --- */

  /** An explanation from this subject's pages, with its strategy and sources. */
  /** One tutor turn. ``strategyId`` asks for a particular way of explaining. */
  async agentChat(subjectId, message, history = [], strategyId = null) {
    const body = { subject_id: subjectId, message, history };
    if (strategyId) body.strategy_id = strategyId;
    return request("/api/agent/chat", { method: "POST", body: JSON.stringify(body) });
  },
};

/**
 * The dashboard payload. Everything here is read from the API on every load:
 * subjects, per-topic mastery, the activity feed. The plan is derived from
 * those rows (see buildPlan) and the mastery figure is the plain mean of the
 * topics the student has answered — nothing is seeded and nothing is estimated.
 */
async function realDashboard(day, now) {
  const session = currentSession;
  const [subjects, activity] = await Promise.all([
    request("/api/subjects"),
    request("/api/activity?limit=8").catch(() => []),
  ]);
  const masteryLists = await Promise.all(
    subjects.map((s) => api.getMastery(s.id).catch(() => [])),
  );

  const topics = subjects.flatMap((s, i) =>
    (masteryLists[i] || []).map((m) => ({
      id: `${s.id}:${m.topic}`,
      name: m.topic,
      mastery: m.value,
      attempts: m.attempts,
      correct: m.correct,
      subject: s.name,
      subjectId: s.id,
    })),
  );

  const mastery = topics.length
    ? Math.round((topics.reduce((sum, t) => sum + t.mastery, 0) / topics.length) * 100)
    : null;

  const review = topics
    .filter((t) => t.mastery < 0.55)
    .sort((a, b) => a.mastery - b.mastery)
    .slice(0, 3)
    .map((t) => ({
      id: t.id,
      name: t.name,
      mastery: Math.round(t.mastery * 100),
      subjectId: t.subjectId,
    }));

  const usedIcons = new Set();
  const plan = buildPlan(subjects, topics);
  const first = plan.items[0] || null;

  let recommendation;
  if (review.length) {
    recommendation = {
      topic: review[0].name,
      text: "Take a short quiz on it: mastery moves after every answer.",
    };
  } else if (topics.length) {
    recommendation = {
      topic: null,
      text: "Nothing is under 55% mastery. Quiz another subject to widen the picture.",
    };
  } else if (subjects.length) {
    recommendation = {
      topic: null,
      text: "No topic has been quizzed yet. Take a short quiz and the topics you still miss show up here.",
    };
  } else {
    recommendation = {
      topic: null,
      text: "Add a subject and upload a PDF or a photo, then Tabsit can measure what you know.",
    };
  }

  return {
    user: {
      name: session?.name || "there",
      email: session?.email || "",
      initial: (session?.name || "?").trim().charAt(0).toUpperCase(),
    },
    date: day,
    isToday: day === toISODate(now),
    now: now.toISOString(),
    // The title is the topic itself, so no English word ever wraps an Arabic
    // value. The subject and the real number live in the meta row.
    nextStep: first
      ? {
        title: first.title,
        subject: first.subject,
        subjectId: first.subjectId,
        detail: first.detail,
        action: first.action,
      }
      : null,
    plan,
    insights: {
      mastery,
      topicsCounted: topics.length,
      review,
      recommendation,
    },
    notifications: { unread: 0, items: [] },
    subjectCount: subjects.length,
    subjects: subjects.map((s, i) => subjectCard(s, masteryLists[i] || [], usedIcons)),
    activity,
  };
}

export default api;

/* ---------------------------------------------------------------- settings */

/**
 * The Settings screen's three calls. Kept apart from the rest because the screen
 * has exactly these and nothing else, and each one maps to one route.
 */
export const settingsApi = {
  read: () => request("/api/settings"),
  update: (body) => request("/api/settings", { method: "PATCH", body: JSON.stringify(body) }),
  deleteAll: (confirm) =>
    request("/api/settings/data", { method: "DELETE", body: JSON.stringify({ confirm }) }),
  changePassword: (currentPassword, newPassword) =>
    request("/api/auth/password", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    }),
  changeEmail: (password, email) =>
    request("/api/auth/email", { method: "POST", body: JSON.stringify({ password, email }) }),
  deleteAccount: (password, confirm) =>
    request("/api/auth/account", { method: "DELETE", body: JSON.stringify({ password, confirm }) }),
};

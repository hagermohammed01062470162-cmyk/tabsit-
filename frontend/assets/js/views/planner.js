/**
 * planner.js — the Study Planner screen.
 *
 * The screen shows what the student actually saved (tasks, exams, the hours the
 * student can study), then a proposal built from those hours, and the schedule
 * only after the student approves it. Nothing here invents a session: every row
 * comes from /api/planner.
 */

import { skeletonRows } from "../motion.js";
import api from "../api.js";
import { esc } from "../datetime.js";

const $ = (id) => document.getElementById(id);
const icon = (id) => `<svg class="ic" aria-hidden="true"><use href="#i-${id}" /></svg>`;

const DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
const DAY_LABEL = {
  monday: "Mon", tuesday: "Tue", wednesday: "Wed", thursday: "Thu",
  friday: "Fri", saturday: "Sat", sunday: "Sun",
};

let ctx = null;
let wired = false;
let busy = false;

/** "2 h 30 m" for 150, "45 m" for 45, "0 m" for nothing left. */
function duration(minutes) {
  const total = Math.max(0, Math.round(Number(minutes) || 0));
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  if (!hours) return `${rest} m`;
  return rest ? `${hours} h ${rest} m` : `${hours} h`;
}

/** The date part of an ISO date or datetime, without a timezone shift. */
function day(value) {
  return String(value || "").slice(0, 10);
}

function statusLabel(row) {
  if (row.status === "completed") return "done";
  if (row.status === "missed") return "missed";
  return duration(row.duration_minutes);
}

/* ------------------------------------------------------------------ setup */

export function initPlanner(context) {
  if (wired) return;
  wired = true;
  ctx = context;

  renderDays();
  $("taskForm").addEventListener("submit", onAddTask);
  $("examForm").addEventListener("submit", onAddExam);
  $("availabilityForm").addEventListener("submit", onSaveAvailability);
  $("prefsForm").addEventListener("submit", onSavePreferences);
  $("proposeBtn").addEventListener("click", onPropose);
  $("plannerProposal").addEventListener("click", onProposalClick);
  $("plannerTasks").addEventListener("click", onDoneClick);
  $("plannerExams").addEventListener("click", onDoneClick);
  $("plannerSchedule").addEventListener("click", onDoneClick);
}

function renderDays() {
  $("availDays").innerHTML = DAYS.map((d) => `
    <label class="daytoggle">
      <input type="checkbox" name="availDay" value="${d}" checked>
      <span>${DAY_LABEL[d]}</span>
    </label>`).join("");
}

/* ------------------------------------------------------------------- load */

export async function openPlanner() {
  ctx.show("view-planner");
  await load();
}

async function load() {
  let data;
  try {
    data = await api.getPlanner();
  } catch (error) {
    $("plannerHint").textContent = "";
    $("plannerTasks").innerHTML = `<li class="plist__empty">${esc(error.message || "The planner did not answer.")}</li>`;
    $("plannerExams").innerHTML = "";
    $("plannerSchedule").innerHTML = "";
    $("plannerProposal").innerHTML = "";
    return;
  }

  renderTasks(data);
  renderExams(data);
  renderAvailability(data);
  renderPreferences(data);
  renderProposal(data.pending_proposal);
  renderSchedule(data.approved_schedule || []);

  const open = (data.tasks || []).filter((t) => t.status !== "completed").length;
  const exams = (data.exams || []).length;
  $("plannerCount").textContent = `${open} task${open === 1 ? "" : "s"} open · ${exams} exam${exams === 1 ? "" : "s"}`;
}

function renderTasks(data) {
  const tasks = data.tasks || [];
  if (!tasks.length) {
    $("plannerTasks").innerHTML = `<li class="plist__empty">No task saved yet. Add the first one below.</li>`;
    return;
  }
  $("plannerTasks").innerHTML = tasks.map((task) => {
    const left = Math.max(0, task.duration_minutes - task.completed_minutes);
    const meta = [
      `due ${day(task.deadline)}`,
      task.status === "completed" ? "done" : `${duration(left)} left of ${duration(task.duration_minutes)}`,
      task.priority,
    ].join(" · ");
    return `
      <li class="plist__row">
        <span class="plist__main">
          <span class="plist__title" dir="auto">${esc(task.title)}</span>
          <span class="plist__meta">${esc(meta)}</span>
        </span>
        ${task.status === "completed"
    ? `<span class="tagline">${icon("check-circle")} done</span>`
    : `<button class="btn btn--soft btn--small" type="button" data-done="${esc(task.id)}">Mark done</button>`}
      </li>`;
  }).join("");
}

function renderExams(data) {
  const exams = data.exams || [];
  if (!exams.length) {
    $("plannerExams").innerHTML = `<li class="plist__empty">No exam saved yet.</li>`;
    return;
  }
  $("plannerExams").innerHTML = exams.map((exam) => {
    const meta = [
      `starts ${String(exam.exam_at).replace("T", " ").slice(0, 16)}`,
      `${duration(exam.preparation_minutes)} of preparation`,
      `${duration(exam.completed_preparation_minutes)} done`,
    ].join(" · ");
    return `
      <li class="plist__row">
        <span class="plist__main">
          <span class="plist__title" dir="auto">${esc(exam.title)}</span>
          <span class="plist__meta">${esc(meta)}</span>
        </span>
      </li>`;
  }).join("");
}

function renderAvailability(data) {
  const weekly = data.availability || {};
  const parts = DAYS
    .filter((d) => (weekly[d] || []).length)
    .map((d) => `${DAY_LABEL[d]} ${weekly[d].map((i) => `${i.start}–${i.end}`).join(", ")}`);
  $("availabilitySummary").textContent = parts.length
    ? parts.join(" · ")
    : "No hours saved yet. Pick the days and the time you can study, then build a plan.";
}

/** The three numbers every plan is built from, as stored for this student. */
function renderPreferences(data) {
  const prefs = data.preferences || {};
  $("prefSession").value = prefs.session_minutes || 60;
  $("prefBreak").value = prefs.break_minutes ?? 15;
  $("prefMaxDaily").value = prefs.max_daily_minutes || 240;
}

async function onSavePreferences(event) {
  event.preventDefault();
  const preferences = {
    session_minutes: Number($("prefSession").value),
    break_minutes: Number($("prefBreak").value),
    max_daily_minutes: Number($("prefMaxDaily").value),
  };
  $("prefsBtn").disabled = true;
  try {
    await api.setPlannerPreferences(preferences);
    await load();
  } catch (error) {
    $("plannerHint").textContent = error.message || "Could not save those settings.";
  } finally {
    $("prefsBtn").disabled = false;
  }
}

function renderProposal(proposal) {
  const box = $("plannerProposal");
  if (!proposal) {
    box.innerHTML = "";
    return;
  }
  const sessions = proposal.sessions || [];
  const rows = sessions.length
    ? groupByDay(sessions).map(([date, items]) => `
        <div class="proposal__day">${esc(date)}</div>
        <ul class="plist stagger">${items.map((s) => `
          <li class="plist__row">
            <span class="plist__main">
              <span class="plist__title" dir="auto">${esc(s.title)}</span>
              <span class="plist__meta">${esc(`${s.start_time}–${s.end_time} · ${duration(s.duration_minutes)}`)}</span>
            </span>
            <span class="tagline">${esc(s.kind === "exam_prep" ? "exam prep" : "task")}</span>
          </li>`).join("")}</ul>`).join("")
    : `<p class="muted">The proposal is empty: there is no remaining work, or no saved hours to place it in.</p>`;

  const unscheduled = (proposal.unscheduled || []).length
    ? `<div class="proposal__day">Could not fit</div>
       <ul class="plist">${proposal.unscheduled.map((u) => `
         <li class="plist__row">
           <span class="plist__main">
             <span class="plist__title" dir="auto">${esc(u.title)}</span>
             <span class="plist__meta">${esc(`${duration(u.remaining_minutes)} left · due ${day(u.deadline)}`)}</span>
           </span>
         </li>`).join("")}</ul>
       <p class="muted">Add hours, or lower the work, and build the plan again.</p>`
    : "";

  box.innerHTML = `
    <article class="card">
      <div class="answer__head">
        <span class="answer__badge">${icon("calendar")} A proposal, not your schedule yet</span>
        <span class="tagline">${sessions.length} session${sessions.length === 1 ? "" : "s"}</span>
      </div>
      <div class="proposal">${rows}${unscheduled}</div>
      <div class="formrow">
        <button class="btn btn--primary" type="button" data-decide="approve">Approve this plan</button>
        <button class="btn btn--soft" type="button" data-decide="reject">Drop it</button>
      </div>
    </article>`;
}

function renderSchedule(sessions) {
  if (!sessions.length) {
    $("plannerSchedule").innerHTML = `<li class="plist__empty">Nothing approved yet. Build a plan, then approve it.</li>`;
    return;
  }
  $("plannerSchedule").innerHTML = groupByDay(sessions).map(([date, items]) => `
    <li class="proposal__day">${esc(date)}</li>
    ${items.map((s) => `
      <li class="plist__row">
        <span class="plist__main">
          <span class="plist__title" dir="auto">${esc(s.title)}</span>
          <span class="plist__meta">${esc(`${s.start_time}–${s.end_time} · ${statusLabel(s)}`)}</span>
        </span>
        ${s.status === "completed"
    ? `<span class="tagline">${icon("check-circle")} done</span>`
    : `<button class="btn btn--soft btn--small" type="button" data-done="${esc(s.id)}">Mark done</button>`}
      </li>`).join("")}`).join("");
}

/** [[date, sessions], ...] in date order, sessions in start order. */
function groupByDay(sessions) {
  const byDay = new Map();
  for (const session of sessions) {
    const key = session.date || day(session.start);
    if (!byDay.has(key)) byDay.set(key, []);
    byDay.get(key).push(session);
  }
  return [...byDay.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([date, items]) => [date, items.sort((a, b) => String(a.start_time).localeCompare(String(b.start_time)))]);
}

/* ---------------------------------------------------------------- actions */

async function guard(button, work) {
  if (busy) return;
  busy = true;
  const label = button ? button.textContent : "";
  if (button) button.disabled = true;
  try {
    await work();
  } finally {
    busy = false;
    if (button) {
      button.disabled = false;
      if (label) button.textContent = label;
    }
  }
}

async function onAddTask(event) {
  event.preventDefault();
  const title = $("taskTitle").value.trim();
  const deadline = $("taskDeadline").value;
  const minutes = Number($("taskMinutes").value);
  if (!title || !deadline || !minutes) return;
  await guard($("taskBtn"), async () => {
    try {
      await api.addPlannerTask({ title, deadline, duration_minutes: minutes });
      $("taskTitle").value = "";
      ctx.toast("Task saved.");
      await load();
    } catch (error) {
      ctx.toast(error.message || "The task was not saved.");
    }
  });
}

async function onAddExam(event) {
  event.preventDefault();
  const title = $("examTitle").value.trim();
  const examAt = $("examAt").value;
  const prep = Number($("examPrep").value);
  if (!title || !examAt) return;
  await guard($("examBtn"), async () => {
    try {
      await api.addPlannerExam({ title, exam_at: examAt, preparation_minutes: prep });
      $("examTitle").value = "";
      ctx.toast("Exam saved.");
      await load();
    } catch (error) {
      ctx.toast(error.message || "The exam was not saved.");
    }
  });
}

async function onSaveAvailability(event) {
  event.preventDefault();
  const start = $("availStart").value;
  const end = $("availEnd").value;
  const checked = [...document.querySelectorAll('input[name="availDay"]:checked')].map((i) => i.value);
  if (!start || !end) return;
  if (!checked.length) {
    ctx.toast("Pick at least one day.");
    return;
  }
  await guard($("availBtn"), async () => {
    try {
      const weekly = {};
      for (const dayName of checked) weekly[dayName] = [{ start, end }];
      await api.setPlannerAvailability(weekly);
      ctx.toast("Hours saved.");
      await load();
    } catch (error) {
      // The API refuses overlapping intervals with its own Arabic sentence.
      ctx.toast(error.message || "The hours were not saved.");
    }
  });
}

async function onPropose() {
  $("plannerProposal").innerHTML = skeletonRows(3);
  await guard($("proposeBtn"), async () => {
    $("plannerHint").textContent = "Building the plan from your saved hours…";
    try {
      await api.proposePlan();
      await load();
      $("plannerHint").textContent = "";
    } catch (error) {
      $("plannerHint").textContent = "";
      ctx.toast(error.message || "The plan was not built.");
    }
  });
}

async function onProposalClick(event) {
  const button = event.target.closest("[data-decide]");
  if (!button) return;
  const decision = button.dataset.decide;
  await guard(button, async () => {
    try {
      if (decision === "approve") {
        const result = await api.approvePlan();
        ctx.toast(`Approved: ${(result.sessions || []).length} session${(result.sessions || []).length === 1 ? "" : "s"} in your schedule.`);
      } else {
        const result = await api.rejectPlan();
        ctx.toast(result.message || "Proposal dropped. Your schedule is unchanged.");
      }
      await load();
      ctx.refreshDashboard();
    } catch (error) {
      ctx.toast(error.message || "That did not go through.");
    }
  });
}

async function onDoneClick(event) {
  const button = event.target.closest("[data-done]");
  if (!button) return;
  await guard(button, async () => {
    try {
      await api.completePlannerItem(button.dataset.done);
      await load();
      ctx.refreshDashboard();
    } catch (error) {
      ctx.toast(error.message || "That did not go through.");
    }
  });
}

/**
 * datetime.js — every date/time string the UI shows is built here,
 * from the real clock, in the browser's own locale and timezone.
 */

export const pad = (n) => String(n).padStart(2, "0");

/** Local calendar day as "YYYY-MM-DD" (never UTC — no off-by-one days). */
export function toISODate(d = new Date()) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** "YYYY-MM-DD" → local Date at 00:00. */
export function fromISODate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

/** "09:00" → minutes after midnight. */
export function toMinutes(hhmm) {
  const [h, m] = hhmm.split(":").map(Number);
  return h * 60 + m;
}

/** minutes after midnight → "09:00 AM". */
export function formatClock(hhmm, hour12 = true) {
  const [h, m] = hhmm.split(":").map(Number);
  if (!hour12) return `${pad(h)}:${pad(m)}`;
  const suffix = h < 12 ? "AM" : "PM";
  const hour = h % 12 === 0 ? 12 : h % 12;
  return `${pad(hour)}:${pad(m)} ${suffix}`;
}

/** Date → "Sun, Dec 6, 2026". */
export function formatChip(date) {
  return date.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric" });
}

/** Date → "Sunday, December 6, 2026". */
export function formatLong(date) {
  return date.toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric", year: "numeric" });
}

/** Date → "December 2026". */
export function formatMonth(date) {
  return date.toLocaleDateString("en-US", { month: "long", year: "numeric" });
}

/** Date → "Mon, Dec 8". */
export function formatShort(date) {
  return date.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

/** 0–11 morning, 12–16 afternoon, 17–23 evening. */
export function greetingForHour(hour) {
  if (hour < 12) return { text: "Good morning", emoji: "👋" };
  if (hour < 17) return { text: "Good afternoon", emoji: "👋" };
  return { text: "Good evening", emoji: "👋" };
}

/** "2 hours ago" / "just now" / "3 days ago". */
export function relativeTime(iso, now = Date.now()) {
  const diff = Math.max(0, now - new Date(iso).getTime());
  const min = Math.round(diff / 60000);
  if (min < 2) return "just now";
  if (min < 60) return `${min} minutes ago`;
  const hours = Math.round(min / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  const days = Math.round(hours / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

/** Escape anything that goes into innerHTML. */
export function esc(value) {
  return String(value).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}


/**
 * A file name, isolated as a left-to-right run.
 *
 * "محاضرة.pdf" inside an Arabic sentence is an RTL context holding a Latin
 * extension: without isolation the ".pdf" jumps to the wrong end and the name
 * reads backwards. `<bdi dir="ltr">` keeps the whole name in one direction, so
 * the extension always sits at the end of the name.
 */
export function isolate(text) {
  return `<bdi dir="ltr">${esc(text)}</bdi>`;
}

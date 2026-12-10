/**
 * citation.js — what to say next to a quote when the page it came from did not
 * extract cleanly.
 *
 * The server sends `text_quality` with every citation: "ok" when the page read
 * normally, "repaired" when the extraction was put back into reading order, and
 * "suspect" when the page still does not read as Arabic. Saying so is part of
 * the promise that a citation can be checked: a student should know when the
 * words on screen may not match the words in the book.
 */

/** The note for one citation, or "" when the page extracted cleanly. */
export function qualityNote(quality) {
  if (quality === "suspect") {
    return `<p class="cite__note" dir="auto">نص هذه الصفحة غير واضح في الملف الأصلي، فتحقّق من الكتاب قبل الاعتماد على الاقتباس.</p>`;
  }
  if (quality === "repaired") {
    return `<p class="cite__note cite__note--soft" dir="auto">أُعيد ترتيب نص هذه الصفحة آليًا أثناء الاستخراج.</p>`;
  }
  return "";
}

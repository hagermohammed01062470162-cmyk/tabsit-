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

/**
 * The badge that says where in the file a quote is, or "" when the file has no
 * numbered unit. A PDF or an image has pages, a pptx has slides, an xlsx has
 * sheets; a csv, an md, a txt or a docx has none, so the file name alone is
 * shown instead of a page number the student could not find.
 */
const UNIT_LABEL = { page: "صفحة", slide: "شريحة", sheet: "ورقة" };

export function pageBadge(kind, page) {
  const label = UNIT_LABEL[kind || "page"];
  if (!label) return "";
  return `<span class="pagebadge">${label} ${Number(page)}</span>`;
}

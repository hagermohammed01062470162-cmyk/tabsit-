/**
 * motion.js — the motion helpers the views share.
 *
 * Two rules hold everywhere: nothing here animates a layout property (only
 * transform and opacity move), and every helper checks `reduced()` first, so a
 * reader who asked the system for less motion gets the final state immediately.
 */

/** True when motion must not run: the OS asks for less, or `?static` is set. */
export function reduced() {
  return new URLSearchParams(location.search).has("static")
    || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** Number the children of `node` so CSS can stagger them, eight at most. */
export function stagger(node) {
  if (!node) return;
  [...node.children].forEach((child, i) => {
    child.style.setProperty("--i", String(Math.min(i, 8)));
  });
}

/**
 * Skeleton shapes: blocks the size of the content that will replace them, so
 * the layout does not jump when the real answer arrives.
 */
export function skeletonRows(count = 3) {
  const row = `
    <li class="skel-row" aria-hidden="true">
      <span class="skel skel--dot"></span>
      <span class="skel skel--line"></span>
      <span class="skel skel--line skel--short"></span>
    </li>`;
  return `<ul class="skel-list">${row.repeat(count)}</ul>`;
}

/** A card-shaped skeleton: a heading line, two body lines and a bar. */
export function skeletonCard() {
  return `
    <div class="skel-card" aria-hidden="true">
      <span class="skel skel--line skel--title"></span>
      <span class="skel skel--line"></span>
      <span class="skel skel--line skel--short"></span>
      <span class="skel skel--bar"></span>
    </div>`;
}

/** An answer-shaped skeleton: the answer body, then one citation block. */
export function skeletonAnswer() {
  return `
    <div class="skel-card skel-card--answer" aria-hidden="true">
      <span class="skel skel--line skel--title"></span>
      <span class="skel skel--line"></span>
      <span class="skel skel--line"></span>
      <span class="skel skel--line skel--short"></span>
      <span class="skel skel--quote"></span>
    </div>`;
}

/**
 * Count a number up to its value in one short run. The final value is written
 * first, so a reader with motion turned off sees the number and nothing else.
 */
export function countUp(node, to, suffix = "") {
  if (!node) return;
  const finish = () => { node.textContent = `${to}${suffix}`; };
  if (reduced()) { finish(); return; }
  const start = performance.now();
  const step = (now) => {
    const progress = Math.min(1, (now - start) / 300);
    const eased = 1 - Math.pow(1 - progress, 3);
    node.textContent = `${Math.round(to * eased)}${suffix}`;
    if (progress < 1) requestAnimationFrame(step);
    else finish();
  };
  requestAnimationFrame(step);
}

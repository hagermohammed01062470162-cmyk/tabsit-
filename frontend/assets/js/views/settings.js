/**
 * settings.js — the Settings screen: image reading, the account, and its data.
 *
 * Two controls here write to the backend and are read back from it, so what the
 * screen shows after a reload is what the server stored. The other blocks only
 * report what the server already knows: who is signed in, whether a model key is
 * configured, and which folder the data lives in. Deleting everything is one
 * action behind a typed confirmation.
 */

import { settingsApi } from "../api.js";
import { esc } from "../datetime.js";

const $ = (id) => document.getElementById(id);

//: The words the delete action asks for. The server checks them again.
const CONFIRM = "احذف بياناتي";

let ctx = null;
let wired = false;
let current = null;

/** Put the chosen appearance on the document, which every screen reads. */
export function applyTheme({ animate = false } = {}) {
  // Dark is not offered until it passes the contrast check on every screen, so
  // the app is light-only: whatever is stored, the page renders light.
  const root = document.documentElement;
  if (animate) {
    root.classList.add("theme-switching");
    setTimeout(() => root.classList.remove("theme-switching"), 320);
  }
  root.dataset.theme = "light";
}

/**
 * Apply the appearance stored for this account.
 *
 * Called once the session is known, so a reload lands on the theme she chose
 * rather than on the default one for a moment.
 */
export async function applyStoredTheme() {
  try {
    const settings = await settingsApi.read();
    current = settings;
    applyTheme();
    return settings;
  } catch {
    applyTheme();
    return null;
  }
}

function fact(label, value, extra) {
  return `
    <div class="fact">
      <span class="fact__label">${esc(label)}</span>
      <span class="fact__value" dir="auto">${esc(value)}${extra || ""}</span>
    </div>`;
}

function render(settings) {
  current = settings;
  applyTheme({ animate: true });

  const images = $("readImagesChoices");
  if (images) {
    images.querySelectorAll("input[name=readImages]").forEach((input) => {
      input.checked = input.value === settings.read_images;
    });
  }

  const account = $("accountFacts");
  if (account) {
    account.innerHTML = [
      fact("Name", settings.account.name || "—"),
      fact("Email", settings.account.email || "—"),
    ].join("");
  }

  const server = $("serverFacts");
  if (server) {
    server.innerHTML = [
      fact(
        "Model key",
        settings.model_key_configured ? "Configured" : "Not configured",
        settings.model_key_configured ? "" : '<small class="fact__hint">Ask and Tutor cannot answer until it is.</small>',
      ),
      fact("Data folder", settings.data_dir),
    ].join("");
  }
}

async function load() {
  try {
    render(await settingsApi.read());
  } catch (error) {
    const server = $("serverFacts");
    if (server) {
      server.innerHTML = `<div class="empty"><strong>The API did not answer</strong><span>${esc(error.message)}</span></div>`;
    }
  }
}

async function save(patch) {
  try {
    render(await settingsApi.update(patch));
  } catch (error) {
    await load();
    if (ctx && typeof ctx.toast === "function") ctx.toast(`Could not save: ${error.message}`);
  }
}

export function initSettings(context) {
  if (wired) return;
  wired = true;
  ctx = context;

  const images = $("readImagesChoices");
  if (images) {
    images.addEventListener("change", (event) => {
      const input = event.target.closest("input[name=readImages]");
      if (input) save({ read_images: input.value });
    });
  }

  const field = $("deleteConfirm");
  const button = $("deleteDataBtn");
  if (field && button) {
    field.addEventListener("input", () => {
      button.disabled = field.value.trim() !== CONFIRM;
    });
    button.addEventListener("click", async () => {
      if (field.value.trim() !== CONFIRM) return;
      button.disabled = true;
      try {
        await settingsApi.deleteAll(field.value.trim());
        field.value = "";
        if (ctx && typeof ctx.toast === "function") ctx.toast("Your data is deleted. Your account is still here.");
        if (ctx && typeof ctx.refresh === "function") await ctx.refresh();
        await load();
      } catch (error) {
        if (ctx && typeof ctx.toast === "function") ctx.toast(`Could not delete: ${error.message}`);
      } finally {
        button.disabled = field.value.trim() !== CONFIRM;
      }
    });
  }
}

export async function openSettings() {
  if (ctx && typeof ctx.show === "function") ctx.show("view-settings");
  await load();
}

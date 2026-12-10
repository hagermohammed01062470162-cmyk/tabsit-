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
//: The words deleting the account asks for: different words, a different action.
const CONFIRM_ACCOUNT = "احذف حسابي";

let ctx = null;
let wired = false;
let current = null;

/** Put the chosen appearance on the document, which every screen reads. */
export function applyTheme(theme, { animate = false } = {}) {
  const root = document.documentElement;
  const next = theme === "dark" ? "dark" : "light";
  if (animate && root.dataset.theme !== next) {
    root.classList.add("theme-switching");
    setTimeout(() => root.classList.remove("theme-switching"), 320);
  }
  root.dataset.theme = next;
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
    applyTheme(settings.appearance);
    return settings;
  } catch {
    applyTheme("light");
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
  applyTheme(settings.appearance, { animate: true });

  const appearance = $("appearanceChoices");
  if (appearance) {
    appearance.querySelectorAll("input[name=appearance]").forEach((input) => {
      input.checked = input.value === settings.appearance;
    });
  }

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
  const email = $("emailNew");
  if (email && document.activeElement !== email) email.value = settings.account.email || "";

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

  $("appearanceChoices").addEventListener("change", (event) => {
    const input = event.target.closest("input[name=appearance]");
    if (input) save({ appearance: input.value });
  });

  $("passwordForm").addEventListener("submit", onChangePassword);
  $("emailForm").addEventListener("submit", onChangeEmail);
  $("exportLink").addEventListener("click", () => toast("بيتجهز ملف بياناتك…"));

  const accountFields = [$("accountDeletePassword"), $("accountDeleteConfirm")];
  const ready = () => Boolean($("accountDeletePassword").value) && $("accountDeleteConfirm").value.trim() === CONFIRM_ACCOUNT;
  accountFields.forEach((input) => input.addEventListener("input", () => {
    $("deleteAccountBtn").disabled = !ready();
  }));
  $("deleteAccountBtn").addEventListener("click", async () => {
    if (!ready()) return;
    const button = $("deleteAccountBtn");
    button.disabled = true;
    try {
      await settingsApi.deleteAccount($("accountDeletePassword").value, $("accountDeleteConfirm").value.trim());
      accountFields.forEach((input) => { input.value = ""; });
      applyTheme("light");
      if (ctx && typeof ctx.signedOut === "function") await ctx.signedOut("Your account is deleted.");
    } catch (error) {
      toast(error.message || "مقدرتش أحذف الحساب.");
      button.disabled = !ready();
    }
  });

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

function toast(message) {
  if (ctx && typeof ctx.toast === "function") ctx.toast(message);
}

async function onChangePassword(event) {
  event.preventDefault();
  const hint = $("accountHint");
  const next = $("passwordNew").value;
  if (next !== $("passwordRepeat").value) {
    hint.textContent = "كلمة المرور الجديدة وتأكيدها مش زي بعض.";
    return;
  }
  const button = $("passwordBtn");
  button.disabled = true;
  hint.textContent = "";
  try {
    await settingsApi.changePassword($("passwordCurrent").value, next);
    ["passwordCurrent", "passwordNew", "passwordRepeat"].forEach((id) => { $(id).value = ""; });
    toast("تم تغيير كلمة المرور.");
  } catch (error) {
    hint.textContent = error.message || "مقدرتش أغيّر كلمة المرور.";
  } finally {
    button.disabled = false;
  }
}

async function onChangeEmail(event) {
  event.preventDefault();
  const hint = $("accountHint");
  const button = $("emailBtn");
  button.disabled = true;
  hint.textContent = "";
  try {
    await settingsApi.changeEmail($("emailPassword").value, $("emailNew").value.trim());
    $("emailPassword").value = "";
    toast("تم تغيير البريد الإلكتروني.");
    await load();
  } catch (error) {
    hint.textContent = error.message || "مقدرتش أغيّر البريد الإلكتروني.";
  } finally {
    button.disabled = false;
  }
}

export async function openSettings() {
  if (ctx && typeof ctx.show === "function") ctx.show("view-settings");
  await load();
}

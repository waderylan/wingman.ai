// Owner page behavior: render terms and reasons with the shared formatter, show local times,
// keep the Decisions page current, and show the representative working after a chat message is sent.
import { askedText, avatarHue, changedRows, planRows, reasonText, ruleText } from "/static/format.js";
import { icon } from "/static/icons.js";

const json = (el, name) => JSON.parse(el.dataset[name] || "null");
const escape = (text) => String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

function render(root) {
  root.querySelectorAll("i[data-icon]").forEach((el) => { el.outerHTML = icon(el.dataset.icon); });
  root.querySelectorAll(".avatar[data-name]").forEach((el) => el.style.setProperty("--hue", avatarHue(el.dataset.name)));
  root.querySelectorAll("time[datetime]").forEach((el) => {
    el.textContent = new Date(el.getAttribute("datetime")).toLocaleString("en-US", {
      weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short",
    });
  });
  root.querySelectorAll("[data-terms]").forEach((el) => {
    const fields = json(el, "fields"), terms = json(el, "terms");
    const changed = changedRows(fields, json(el, "previous"), terms);
    const before = Object.fromEntries((changed ?? []).map((r) => [r.key, r.before]));
    el.innerHTML = planRows(fields, terms).map((r) => {
      const isChanged = r.key in before;
      const was = isChanged && before[r.key] ? `<span class="was">was ${escape(before[r.key])}</span>` : "";
      return `<div class="${escape(r.key)}${isChanged ? " changed" : ""}"><dt>${escape(r.label)}</dt><dd>${escape(r.value)}${was}</dd></div>`;
    }).join("");
    const same = el.parentElement.querySelector("[data-same]");
    if (same) same.hidden = !(changed && changed.length === 0);
  });
  root.querySelectorAll("[data-reasons]").forEach((el) => {
    const fields = json(el, "fields");
    el.textContent = json(el, "reasons").map((r) => reasonText(r, fields)).join(", ");
  });
  root.querySelectorAll("[data-rule]").forEach((el) => { el.textContent = ruleText(json(el, "rule"), json(el, "fields")); });
  root.querySelectorAll("[data-asked]").forEach((el) => { el.textContent = askedText(el.dataset.asked, json(el, "fields")); });
}

function keepDecisionsCurrent() {
  const content = document.getElementById("content");
  setInterval(async () => {
    if (document.hidden || content.contains(document.activeElement) && document.activeElement.tagName === "BUTTON") return;
    try {
      const response = await fetch(location.pathname, { credentials: "same-origin" });
      if (!response.ok || response.redirected) return;
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const next = page.getElementById("content");
      if (next && next.dataset.version !== content.dataset.version) {
        render(next);
        content.replaceChildren(...next.childNodes);
        content.dataset.version = next.dataset.version;
        document.querySelector(".segmented").replaceWith(page.querySelector(".segmented"));
      }
    } catch {
      // Offline: keep showing the last page.
    }
  }, 4000);
}

function chat() {
  const form = document.getElementById("composer");
  const box = form.querySelector("textarea");
  const thread = document.getElementById("thread");
  const fit = () => { box.style.height = "auto"; box.style.height = `${box.scrollHeight}px`; };
  box.addEventListener("input", fit);
  box.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); form.requestSubmit(); }
  });
  form.addEventListener("submit", (event) => {
    const text = box.value.trim();
    if (!text || box.readOnly) { event.preventDefault(); return; }
    thread.querySelector(".empty")?.remove();
    thread.insertAdjacentHTML("beforeend", `<div class="bubble me">${escape(text)}</div><div class="bubble typing"><span class="dots"><i></i><i></i><i></i></span></div>`);
    box.readOnly = true;
    form.querySelector("button").disabled = true;
    window.scrollTo(0, document.body.scrollHeight);
  });
  thread.querySelectorAll(".prompt").forEach((button) => button.addEventListener("click", () => {
    box.value = button.textContent;
    fit();
    box.focus();
  }));
  window.scrollTo(0, document.body.scrollHeight);
  box.focus();
}

render(document);
if (document.getElementById("composer")) chat();
if (document.getElementById("content")?.dataset.live) keepDecisionsCurrent();

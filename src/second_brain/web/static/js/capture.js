// The capture box. What is typed is kept on the device until the server has the note, so a
// closed app or a failed save loses nothing.

import { api } from "./api.js";
import { h } from "./dom.js";

const DRAFT = "draft";

export function captureView({ onKept }) {
  const status = h("p", { class: "status", role: "status" });
  const say = (text, failed = false) => {
    status.textContent = text;
    status.classList.toggle("error", failed);
  };
  const text = h("textarea", {
    class: "ruled",
    "aria-label": "New note",
    placeholder: "Write a thought, paste a note or a link",
    value: localStorage.getItem(DRAFT) ?? "",
    oninput: () => {
      localStorage.setItem(DRAFT, text.value);
      say("");
    },
    onkeydown: (event) => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) keep();
    },
  });
  const button = h("button", { class: "primary", type: "button", onclick: () => keep() }, "Keep");

  async function save(request) {
    button.disabled = true;
    say("Keeping…");
    try {
      const note = await request();
      say("Kept.");
      onKept(note);
      return true;
    } catch (error) {
      say(`Not kept: ${error.message}`, true);
      return false;
    } finally {
      button.disabled = false;
    }
  }

  async function keep() {
    const content = text.value;
    if (!content.trim() || button.disabled) return;
    const kept = await save(() => api("/notes", { method: "POST", json: { content } }));
    // More may have been typed while it was saving; only what was sent is cleared.
    if (kept && text.value === content) {
      text.value = "";
      localStorage.removeItem(DRAFT);
    }
  }

  const file = h("input", {
    type: "file",
    accept: ".md,.markdown,text/markdown",
    hidden: true,
    onchange: async () => {
      const [chosen] = file.files;
      if (!chosen) return;
      const form = new FormData();
      form.append("file", chosen);
      await save(() => api("/notes/upload", { method: "POST", form }));
      file.value = "";
    },
  });

  return h(
    "section",
    { class: "entry write" },
    h(
      "div",
      { class: "body" },
      text,
      h("div", { class: "actions" }, button, h("button", { class: "link", type: "button", onclick: () => file.click() }, "Add a .md file"), file),
      status,
    ),
  );
}

// Every note, newest first, a page at a time.

import { api } from "./api.js";
import { day, entry, firstLine, h, time, titleNodes, titleOf } from "./dom.js";

const PAGE = 30;
// An AI title arrives a few seconds after capture.
const TITLE_CHECKS_MS = [3000, 4000, 8000, 15000];

function snippet(content) {
  return content.replace(/^#{1,6}\s.*$/gm, "").replace(/^\s*[-*+]\s+/gm, "").replace(/[*`>|]/g, "").trim().slice(0, 240);
}

export function noteEntry(note) {
  const title = titleOf(note);
  let text = snippet(note.content);
  // An untitled note is headed by its first line, which need not be shown twice.
  if (!note.title && !note.ai_title && firstLine(note.content) === title) text = text.split("\n").slice(1).join("\n").trim();
  return entry(
    [h("b", null, day(note.created_at)), h("span", null, time(note.created_at)), h("span", null, note.kind)],
    h("a", { class: "note-link", href: `#/note/${note.id}` }, h("h3", null, titleNodes(note)), text && h("p", { class: "snippet" }, text)),
    { "data-note": note.id },
  );
}

export function timeline() {
  const list = h("div");
  const notice = h("p", { class: "quiet" });
  const more = h("button", { type: "button", hidden: true, onclick: () => load() }, "Older notes");
  const element = h("div", null, list, entry(null, [notice, more]));
  let loaded = 0;
  let current = null;

  const find = (id) => list.querySelector(`[data-note="${CSS.escape(id)}"]`);
  const mark = () => {
    for (const each of list.children) each.classList.toggle("current", each.dataset.note === current);
  };

  async function load() {
    more.disabled = true;
    notice.textContent = "";
    try {
      const page = await api(`/notes?limit=${PAGE}&offset=${loaded}`);
      // A capture since the last page shifts every offset by one; skip what is already shown.
      list.append(...page.notes.filter((n) => !find(n.id)).map(noteEntry));
      loaded += page.notes.length;
      more.hidden = loaded >= page.total;
      if (!page.total) notice.textContent = "Nothing kept yet. Write the first one above.";
      mark();
    } catch (error) {
      notice.textContent = error.message;
      more.hidden = false;
    } finally {
      more.disabled = false;
    }
  }

  function replace(note) {
    find(note.id)?.replaceWith(noteEntry(note));
    mark();
  }

  async function awaitTitle(note) {
    for (const wait of TITLE_CHECKS_MS) {
      await new Promise((resolve) => setTimeout(resolve, wait));
      const fresh = await api(`/notes/${note.id}`).catch(() => null);
      if (!fresh) return;
      if (fresh.ai_title) return replace(fresh);
    }
  }

  load();
  return {
    element,
    replace,
    add(note) {
      notice.textContent = "";
      // Keeping the same text twice returns the note that is already there.
      if (find(note.id)) return;
      list.prepend(noteEntry(note));
      loaded += 1;
      if (!note.ai_title) awaitTitle(note);
    },
    remove(id) {
      if (!find(id)) return;
      find(id).remove();
      loaded -= 1;
    },
    current(id) {
      current = id;
      mark();
    },
  };
}

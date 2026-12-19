// The page: login, the router, and the main column (capture, find, timeline). Views live in
// the URL's fragment, so the back button works and a note has an address.

import { api, whenLoggedOut } from "./api.js";
import { answerView } from "./ask.js";
import { entry, h } from "./dom.js";
import { noteView } from "./note.js";
import { settingsView } from "./settings.js";
import { captureView } from "./capture.js";
import { noteEntry, timeline } from "./timeline.js";

const root = document.getElementById("app");
history.scrollRestoration = "manual";
let page = null; // the parts of the signed-in page, once built

function header() {
  return h(
    "header",
    { class: "entry" },
    h("div", { class: "body" }, h("a", { class: "brand", href: "#/" }, "Second Brain"), h("a", { href: "#/settings" }, "Settings")),
  );
}

function showLogin(message) {
  page = null;
  document.body.className = "single";
  const password = h("input", { type: "password", name: "password", autocomplete: "current-password", required: true });
  const problem = h("p", { class: "error", role: "alert" }, message);
  const form = h(
    "form",
    {
      onsubmit: async (event) => {
        event.preventDefault();
        problem.textContent = "";
        try {
          await api("/auth/login", { method: "POST", json: { password: password.value } });
          start();
        } catch (error) {
          problem.textContent = error.message;
        }
      },
    },
    h("h1", null, "Second Brain"),
    h("label", { class: "field" }, "Password", password),
    h("div", { class: "actions" }, h("button", { class: "primary", type: "submit" }, "Log in")),
    problem,
  );
  root.replaceChildren(h("main", { class: "sheet" }, entry(null, form)));
  password.focus();
}

/** The main column: what you write, what you look for, and either results or the timeline. */
function home() {
  const results = h("div");
  const list = timeline();
  const capture = captureView({ onKept: (note) => list.add(note) });
  const answer = h("div", { "aria-live": "polite" });
  let typing = 0;
  let searching = null;
  let asking = null;

  const show = (node) => {
    for (const each of [list.element, results, answer]) each.hidden = each !== node;
  };
  const clear = () => {
    clearTimeout(typing);
    searching?.abort();
    asking?.abort();
  };

  const box = h("input", {
    type: "search",
    "aria-label": "Find a note, or ask a question",
    placeholder: "Search or ask a question",
    maxlength: 1000,
    enterkeyhint: "go",
    oninput: () => {
      clear();
      const query = box.value.trim();
      if (query.length < 3) return show(list.element);
      typing = setTimeout(() => search(query), 400);
    },
  });

  async function search(query) {
    searching = new AbortController();
    try {
      const { hits } = await api(`/search?${new URLSearchParams({ q: query, k: "20" })}`, { signal: searching.signal });
      // Several chunks of one note are one result.
      const notes = new Map();
      for (const hit of hits) if (!notes.has(hit.note.id)) notes.set(hit.note.id, hit);
      results.replaceChildren(
        ...[...notes.values()].map((hit) => noteEntry({ ...hit.note, content: hit.text })),
        ...(notes.size ? [] : [entry(null, h("p", { class: "quiet" }, "No note matches. Press Ask to put it as a question."))]),
      );
      show(results);
    } catch (error) {
      if (error.name === "AbortError") return;
      results.replaceChildren(entry(null, h("p", { class: "error" }, error.message)));
      show(results);
    }
  }

  const form = h(
    "form",
    {
      class: "entry find",
      role: "search",
      onsubmit: (event) => {
        event.preventDefault();
        const question = box.value.trim();
        if (!question) return box.focus();
        clear();
        box.blur();
        asking = new AbortController();
        show(answer);
        answerView(answer, question, asking.signal);
        if (location.hash !== "#/") location.hash = "#/";
      },
    },
    h("div", { class: "body" }, box, h("button", { type: "submit" }, "Ask")),
  );

  show(list.element);
  return {
    element: h("div", null, capture, form, answer, results, list.element),
    list,
    focus: () => {
      clear();
      box.value = "";
      show(list.element);
    },
  };
}

function build() {
  document.body.className = "";
  const content = h("div");
  const main = h("main", { class: "sheet main" }, header(), content);
  const pane = h("section", { class: "sheet pane", "aria-label": "Note" });
  const book = h("div", { class: "book" }, main, pane);
  root.replaceChildren(book);
  const column = home();
  return { book, main, pane, content, column };
}

function route() {
  if (!page) return;
  const [, view, id] = location.hash.split("/");
  const reading = view === "note" && Boolean(id);
  // On a phone the note replaces the page, so the page's scroll position is kept for the way back.
  const wasReading = page.book.classList.contains("reading");
  if (reading && !wasReading) page.scroll = window.scrollY;
  page.book.classList.toggle("reading", reading);
  page.column.list.current(reading ? id : null);
  if (reading) {
    noteView(page.pane, id, {
      onChange: (note) => page.column.list.replace(note),
      onDelete: (gone) => {
        page.column.list.remove(gone);
        location.hash = "#/";
      },
    });
  } else {
    page.pane.replaceChildren(entry(null, h("p", { class: "quiet" }, "A note or a source you open appears here.")));
    delete page.pane.dataset.note;
  }
  // A note opens beside whatever was there; settings and home take the main column.
  if (view === "settings") page.content.replaceChildren(settingsView({ onLogout: () => showLogin() }));
  else if (!reading && page.content.firstChild !== page.column.element) page.content.replaceChildren(page.column.element);
  else if (reading && !page.content.firstChild) page.content.replaceChildren(page.column.element);
  if (reading) window.scrollTo(0, 0);
  else if (wasReading) window.scrollTo(0, page.scroll ?? 0);
}

async function start() {
  try {
    await api("/auth/me");
  } catch (error) {
    if (error.status !== 401) showLogin(error.message);
    else showLogin();
    return;
  }
  page = build();
  route();
}

whenLoggedOut(() => page && showLogin("Your session ended. Log in again."));
window.addEventListener("hashchange", route);
document.addEventListener("click", (event) => {
  // The name takes you back to the timeline, whatever was typed in the box.
  if (event.target.closest?.("a.brand")) page?.column.focus();
});
// Wakes a scaled-to-zero server while the owner is still typing.
fetch("/health").catch(() => {});
start();

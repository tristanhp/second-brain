// A question and its answer: statements, each with numbered quotes that open the source.

import { ask } from "./api.js";
import { day, entry, h, titleOf } from "./dom.js";
import { openAt } from "./note.js";
import { noteEntry } from "./timeline.js";

const STEPS = { analyzing: "Reading the question", searching: "Looking through your notes", writing: "Writing the answer", checking: "Checking the quotes" };
const NOTHING = {
  no_match: "Nothing in your notes is close to this question.",
  not_answerable: "Your notes come near this, but don't answer it.",
  unverified: "An answer was written, but its quotes could not be found in the notes, so it isn't shown.",
};

function statements(result) {
  const sources = [];
  const number = (citation) => {
    let i = sources.findIndex((s) => s.note.id === citation.note.id && s.quote === citation.quote);
    if (i < 0) i = sources.push(citation) - 1;
    return i;
  };
  const highlight = (i) => {
    for (const each of body.querySelectorAll("[data-source]")) each.classList.toggle("on", each.dataset.source === String(i));
  };
  const open = (i) => {
    highlight(i);
    openAt(sources[i].note.id, sources[i].quote);
  };

  const paragraphs = result.statements.map((statement) =>
    h(
      "p",
      { class: "statement" },
      statement.text,
      statement.citations.map(number).map((i) =>
        h("sup", null, h("button", { type: "button", "data-source": i, "aria-label": `Source ${i + 1}`, onclick: () => open(i) }, String(i + 1))),
      ),
    ),
  );
  const notes = h(
    "ol",
    { class: "sources" },
    sources.map((source, i) =>
      h(
        "li",
        { "data-source": i },
        h("q", null, source.quote),
        h(
          "a",
          {
            href: `#/note/${source.note.id}`,
            onclick: (event) => {
              event.preventDefault();
              open(i);
            },
          },
          `${titleOf({ ...source.note, content: "" }) || "Untitled"}, ${day(source.note.created_at)}`,
        ),
      ),
    ),
  );
  const body = h("div", null, paragraphs, result.outcome === "partial" && h("p", { class: "quiet" }, "Part of the answer was left out: its quote could not be verified."), notes);
  return body;
}

export async function answerView(container, question, signal) {
  const progress = h("p", { class: "quiet" }, "Asking…");
  const body = h("div", null, h("h2", null, question), progress);
  const margin = h("b", null, "Asked");
  container.replaceChildren(entry(margin, body));
  try {
    const result = await ask(question, { signal, onProgress: (step) => (progress.textContent = `${STEPS[step] ?? step}…`) });
    if (signal.aborted) return;
    const { date_from: from, date_to: to } = result.plan;
    const period = from || to ? h("p", { class: "quiet" }, `Looked at ${from ? `from ${day(from)}` : ""} ${to ? `to ${day(to)}` : ""}`) : null;
    if (result.outcome === "list") {
      const count = result.total === 1 ? "1 note" : `${result.total} notes`;
      const shown = result.total > result.notes.length ? `, the newest ${result.notes.length} shown` : "";
      progress.textContent = `${count}${shown}.`;
      if (period) body.append(period);
      container.append(...result.notes.map(noteEntry));
    } else {
      progress.remove();
      if (period) body.append(period);
      body.append(result.outcome === "not_found" ? h("p", null, NOTHING[result.reason]) : statements(result));
    }
  } catch (error) {
    if (signal.aborted) return;
    progress.className = "error";
    progress.textContent = error.message;
  }
}

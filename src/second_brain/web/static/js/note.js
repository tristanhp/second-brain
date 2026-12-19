// One note: read it, edit it, go back to an earlier version, or delete it.

import { api } from "./api.js";
import { day, entry, externalLink, h, time, titleNodes } from "./dom.js";
import { highlight } from "./highlight.js";
import { markdown } from "./markdown.js";

let pendingQuote = null;
let reload = null;

/** Opens a note at a quote, also when that note is already open. */
export function openAt(id, quote) {
  pendingQuote = quote;
  if (location.hash === `#/note/${id}`) reload?.();
  else location.hash = `#/note/${id}`;
}

const backLink = () => h("a", { class: "back", href: "#/" }, "← Back");

export function noteView(pane, id, hooks) {
  let note = null;

  const frame = (margin, ...body) => {
    pane.replaceChildren(entry(null, backLink()), entry(margin, body));
  };

  async function load() {
    pane.dataset.note = id;
    if (note?.id !== id) frame(null, h("p", { class: "quiet" }, "Opening…"));
    try {
      note = await api(`/notes/${id}`);
    } catch (error) {
      if (pane.dataset.note === id) frame(null, h("p", { class: "error" }, error.message));
      return;
    }
    // Another note may have been opened while this one was loading.
    if (pane.dataset.note === id) read();
  }

  function read() {
    const margin = [
      h("b", null, day(note.created_at)),
      h("span", null, time(note.created_at)),
      h("span", null, note.kind),
      note.tags.map((tag) => h("span", null, tag)),
      h("button", { class: "link", type: "button", onclick: () => edit() }, "Edit"),
      h("button", { class: "link", type: "button", onclick: () => history() }, note.version === 1 ? "History" : `${note.version} versions`),
    ];
    const text = h("div", { class: "text" }, markdown(note.content));
    frame(margin, h("h1", null, titleNodes(note)), note.source_url && h("p", null, externalLink(note.source_url)), text);
    if (pendingQuote) {
      const mark = highlight(text, pendingQuote);
      pendingQuote = null;
      mark?.scrollIntoView({ block: "center" });
    } else pane.scrollTop = 0;
  }

  /** The edit form. `draft` carries what was typed over a conflict. */
  function edit(draft = note, base = note.version, problem = "") {
    // The box shows the title in use. Leaving the AI's there keeps it the AI's.
    const title = h("input", { type: "text", value: draft.title ?? note.ai_title ?? "" });
    const content = h("textarea", { class: "ruled edit", "aria-label": "Note text", value: draft.content });
    const tags = h("input", { type: "text", value: draft.tags.join(", ") });
    const url = note.kind === "link" ? h("input", { type: "url", value: draft.source_url ?? "" }) : null;
    const error = h("p", { class: "error", role: "alert" }, problem);
    const save = h("button", { class: "primary", type: "submit" }, "Save");

    const typed = () => {
      const given = title.value.trim();
      const untouched = !draft.title && given === (note.ai_title ?? "");
      return {
        title: untouched ? null : given || null,
        content: content.value,
        tags: tags.value.split(",").map((t) => t.trim()).filter(Boolean),
        kind: note.kind,
        source_url: url ? url.value.trim() : note.source_url,
      };
    };

    async function submit(event) {
      event.preventDefault();
      const { source_url, ...fields } = typed();
      save.disabled = true;
      error.textContent = "";
      try {
        note = await api(`/notes/${id}`, { method: "PUT", json: { ...fields, url: source_url, base_version: base } });
        hooks.onChange(note);
        read();
      } catch (failure) {
        save.disabled = false;
        if (failure.status === 409 && failure.body?.current) {
          note = failure.body.current;
          edit(typed(), note.version, "This note changed elsewhere since you opened it. Your text is below; History has the other version. Save again to replace it.");
        } else error.textContent = `Not saved: ${failure.message}`;
      }
    }

    frame(
      h("b", null, "Editing"),
      h(
        "form",
        { onsubmit: submit },
        h("label", { class: "field" }, "Title", title),
        url && h("label", { class: "field" }, "Link", url),
        content,
        h("label", { class: "field" }, "Tags, separated by commas", tags),
        h(
          "div",
          { class: "actions" },
          save,
          h("button", { type: "button", onclick: () => read() }, "Cancel"),
          deleteButton(),
        ),
        error,
      ),
    );
  }

  /** Two presses, so one slip deletes nothing. */
  function deleteButton() {
    let armed = false;
    const button = h(
      "button",
      {
        class: "link danger",
        type: "button",
        onclick: async () => {
          if (!armed) {
            armed = true;
            button.textContent = "Press again to delete";
            return;
          }
          button.disabled = true;
          try {
            await api(`/notes/${id}`, { method: "DELETE" });
            hooks.onDelete(id);
          } catch (error) {
            button.disabled = false;
            button.textContent = `Not deleted: ${error.message}`;
          }
        },
      },
      "Delete note",
    );
    return button;
  }

  async function history() {
    const list = h("div");
    frame(h("b", null, "History"), h("h2", null, titleNodes(note)), h("button", { class: "link", type: "button", onclick: () => read() }, "Back to the note"), list);
    let versions;
    try {
      versions = await api(`/notes/${id}/versions`);
    } catch (error) {
      list.replaceChildren(h("p", { class: "error" }, error.message));
      return;
    }
    list.replaceChildren(
      ...versions.map((version) => {
        const latest = version.version === note.version;
        const text = h("div", { class: "text", hidden: true }, version.title && h("h3", null, version.title), markdown(version.content));
        const restore = h(
          "button",
          {
            type: "button",
            onclick: async () => {
              restore.disabled = true;
              try {
                note = await api(`/notes/${id}/restore`, { method: "POST", json: { version: version.version } });
                hooks.onChange(note);
                read();
              } catch (error) {
                restore.disabled = false;
                restore.textContent = `Not restored: ${error.message}`;
              }
            },
          },
          "Restore",
        );
        return h(
          "div",
          null,
          h(
            "div",
            { class: "row" },
            h("div", null, `Version ${version.version}${latest ? " (current)" : ""}`, h("div", { class: "meta" }, `${day(version.created_at)}, ${time(version.created_at)}, by ${version.author}`)),
            h("div", { class: "actions" }, h("button", { class: "link", type: "button", onclick: () => (text.hidden = !text.hidden) }, "View"), !latest && restore),
          ),
          text,
        );
      }),
    );
  }

  reload = load;
  load();
}

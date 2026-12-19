// What can reach the notes besides this page: API tokens and connected apps.

import { api } from "./api.js";
import { day, entry, h } from "./dom.js";

const used = (at) => (at ? `last used ${day(at)}` : "never used");

/** A list of credentials, each revocable with two presses. */
function credentials({ path, name, describe, empty }) {
  const list = h("div");
  async function refresh() {
    try {
      const live = (await api(path)).filter((item) => !item.revoked_at);
      list.replaceChildren(
        ...live.map((item) => {
          let armed = false;
          const button = h(
            "button",
            {
              class: "link danger",
              type: "button",
              onclick: async () => {
                if (!armed) {
                  armed = true;
                  button.textContent = "Press again";
                  return;
                }
                try {
                  await api(`${path}/${item.id}`, { method: "DELETE" });
                  refresh();
                } catch (error) {
                  button.textContent = error.message;
                }
              },
            },
            "Revoke",
          );
          return h("div", { class: "row" }, h("div", null, name(item), h("div", { class: "meta" }, describe(item))), button);
        }),
        ...(live.length ? [] : [h("p", { class: "quiet" }, empty)]),
      );
    } catch (error) {
      list.replaceChildren(h("p", { class: "error" }, error.message));
    }
  }
  refresh();
  return { list, refresh };
}

function tokenForm(onCreated) {
  const name = h("input", { type: "text", required: true, maxlength: 64 });
  const write = h("input", { type: "checkbox" });
  const days = h("input", { type: "number", min: 1, max: 3650, inputmode: "numeric" });
  const outcome = h("div", { role: "status" });
  const form = h(
    "form",
    {
      onsubmit: async (event) => {
        event.preventDefault();
        const scopes = write.checked ? ["notes:read", "notes:write"] : ["notes:read"];
        try {
          const created = await api("/tokens", { method: "POST", json: { name: name.value, scopes, expires_in_days: days.value ? Number(days.value) : null } });
          const copy = h("button", { type: "button", onclick: () => navigator.clipboard.writeText(created.token).then(() => (copy.textContent = "Copied")) }, "Copy");
          outcome.replaceChildren(h("p", null, "Copy it now: it is not shown again."), h("code", { class: "secret" }, created.token), h("div", { class: "actions" }, copy));
          form.reset();
          onCreated();
        } catch (error) {
          outcome.replaceChildren(h("p", { class: "error" }, error.message));
        }
      },
    },
    h("label", { class: "field" }, "Name of the new token", name),
    h("label", { class: "check" }, write, h("span", null, "Allow it to add and change notes")),
    h("label", { class: "field" }, "Days until it expires (empty: never)", days),
    h("div", { class: "actions" }, h("button", { type: "submit" }, "Create token")),
  );
  return [form, outcome];
}

export function settingsView({ onLogout }) {
  const tokens = credentials({
    path: "/tokens",
    name: (t) => t.name,
    describe: (t) => `${t.prefix}… · ${t.scopes.join(", ")} · ${used(t.last_used_at)}${t.expires_at ? ` · expires ${day(t.expires_at)}` : ""}`,
    empty: "No tokens.",
  });
  const grants = credentials({
    path: "/oauth/grants",
    name: (g) => g.client_name,
    describe: (g) => `${g.scopes.join(", ")} · approved ${day(g.created_at)} · ${used(g.last_used_at)}`,
    empty: "No connected apps.",
  });
  const problem = h("p", { class: "error", role: "alert" });
  const logout = (path, label) =>
    h(
      "button",
      {
        type: "button",
        onclick: async () => {
          try {
            await api(path, { method: "POST" });
            onLogout();
          } catch (error) {
            problem.textContent = error.message;
          }
        },
      },
      label,
    );

  return h(
    "div",
    null,
    entry(h("b", null, "Apps"), [h("h2", null, "Connected apps"), h("p", { class: "quiet" }, "Apps you approved, such as a Claude connector. Each name is the app's own claim."), grants.list]),
    entry(h("b", null, "Scripts"), [h("h2", null, "API tokens"), tokens.list, tokenForm(tokens.refresh)]),
    entry(h("b", null, "Session"), [h("h2", null, "This device"), h("div", { class: "actions" }, logout("/auth/logout", "Log out"), logout("/auth/logout-everywhere", "Log out everywhere")), problem]),
  );
}

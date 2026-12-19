// Elements are built here and nowhere else. Text is only ever set as text, so nothing a note
// contains can become markup.

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) el.addEventListener(name.slice(2), value);
    else if (name === "class") el.className = value;
    else if (name === "value") el.value = value;
    else el.setAttribute(name, value === true ? "" : value);
  }
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

/** A notebook line: something in the margin, something on the page. */
export function entry(margin, body, attrs) {
  return h(
    "article",
    { ...attrs, class: `entry ${attrs?.class ?? ""}` },
    h("div", { class: "margin" }, margin),
    h("div", { class: "body" }, body),
  );
}

const DAY = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });
const DAY_YEAR = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });
const TIME = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });

export function day(iso) {
  const date = new Date(iso);
  const thisYear = date.getFullYear() === new Date().getFullYear();
  return (thisYear ? DAY : DAY_YEAR).format(date);
}

export const time = (iso) => TIME.format(new Date(iso));

export function firstLine(content) {
  const line = content.split("\n").find((l) => l.trim()) ?? "";
  return line.replace(/^#+\s*/, "").trim().slice(0, 80);
}

export const titleOf = (note) => note.title || note.ai_title || firstLine(note.content ?? "");

export function titleNodes(note) {
  return [titleOf(note), !note.title && note.ai_title ? h("i", { class: "ai" }, "ai title") : null];
}

/** Only http and https addresses become links. */
export function externalLink(url, label = url) {
  if (!/^https?:\/\//i.test(url)) return label;
  return h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, label);
}

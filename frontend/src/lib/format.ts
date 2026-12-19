const DAY = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });
const DAY_YEAR = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });
const TIME = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });

export function day(iso: string): string {
  const date = new Date(iso);
  return (date.getFullYear() === new Date().getFullYear() ? DAY : DAY_YEAR).format(date);
}

export const time = (iso: string) => TIME.format(new Date(iso));

export function firstLine(content: string): string {
  const line = content.split("\n").find((l) => l.trim()) ?? "";
  return line.replace(/^#+\s*/, "").trim().slice(0, 80);
}

export const titleOf = (note: { title: string | null; ai_title: string | null; content?: string }) =>
  note.title || note.ai_title || firstLine(note.content ?? "") || "Untitled";

export const isWebLink = (url: string) => /^https?:\/\//i.test(url);

export function snippet(content: string): string {
  return content
    .replace(/^#{1,6}\s.*$/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/[*`>|]/g, "")
    .trim()
    .slice(0, 240);
}

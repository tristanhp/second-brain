import type { Note } from "../lib/api";
import { day, firstLine, snippet, time, titleOf } from "../lib/format";
import { Card } from "./paper/card";

export const AiMark = () => <span className="caps ml-2 whitespace-nowrap !text-[10px]">ai title</span>;

export function NoteCard({ note, current = false }: { note: Note; current?: boolean }) {
  const title = titleOf(note);
  let text = snippet(note.content);
  // An untitled note is headed by its first line, which need not be shown twice.
  if (!note.title && !note.ai_title && firstLine(note.content) === title) text = text.split("\n").slice(1).join("\n").trim();
  return (
    <a href={`#/note/${note.id}`} className="group block" data-note={note.id}>
      <Card className={`px-4 py-3 transition-transform group-hover:-translate-y-0.5 ${current ? "!border-(--pen)" : ""}`}>
        <p className="caps flex justify-between gap-3 border-b border-(--margin) pb-1">
          <span>{day(note.created_at)} · {time(note.created_at)}</span>
          <span>{note.kind}</span>
        </p>
        <h3 className="mt-2 text-[18px] font-semibold leading-snug">
          {title}
          {!note.title && note.ai_title && <AiMark />}
        </h3>
        {text && <p className="mt-1 line-clamp-3 text-[15px] text-(--ink-muted)">{text}</p>}
      </Card>
    </a>
  );
}

// The main column: what you write, what you look for, and either results or the timeline.

import { useEffect, useRef, useState } from "react";

import { api, messageOf, type Note } from "../lib/api";
import type { Timeline } from "../lib/timeline";
import { Answer } from "./Answer";
import { Capture } from "./Capture";
import { NoteCard } from "./NoteCard";
import { Button } from "./paper/button";
import { Input } from "./paper/input";

interface Props {
  timeline: Timeline;
  current: string;
  reset: number;
  openAt: (id: string, quote: string) => void;
}

type Hit = { text: string; note: Note };

export function Home({ timeline, current, reset, openAt }: Props) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<{ notes: Note[]; error: string } | null>(null);
  const [question, setQuestion] = useState<{ text: string; asked: number } | null>(null);
  const box = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setQuery("");
    setFound(null);
    setQuestion(null);
  }, [reset]);

  // Search as you type, after a short pause.
  useEffect(() => {
    const words = query.trim();
    setFound(null);
    if (words.length < 3 || question?.text === words) return;
    const stop = new AbortController();
    const pause = setTimeout(async () => {
      try {
        const { hits } = await api<{ hits: Hit[] }>(`/search?${new URLSearchParams({ q: words, k: "20" })}`, { signal: stop.signal });
        // Several chunks of one note are one result.
        const notes = new Map<string, Note>();
        for (const hit of hits) if (!notes.has(hit.note.id)) notes.set(hit.note.id, { ...hit.note, content: hit.text });
        setFound({ notes: [...notes.values()], error: "" });
      } catch (error) {
        if (!stop.signal.aborted) setFound({ notes: [], error: messageOf(error) });
      }
    }, 400);
    return () => {
      clearTimeout(pause);
      stop.abort();
    };
  }, [query, question]);

  const card = (note: Note) => <NoteCard key={note.id} note={note} current={note.id === current} />;
  const showTimeline = !found && !question;

  return (
    <div className="column">
      <Capture onKept={timeline.add} />
      <form
        role="search"
        className="flex items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          const words = query.trim();
          if (!words) return box.current?.focus();
          box.current?.blur();
          setFound(null);
          setQuestion((now) => ({ text: words, asked: (now?.asked ?? 0) + 1 }));
          location.hash = "#/";
        }}
      >
        <Input
          ref={box}
          type="search"
          aria-label="Find a note, or ask a question"
          placeholder="Search or ask a question"
          maxLength={1000}
          enterKeyHint="go"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setQuestion(null);
          }}
        />
        <Button type="submit" variant="paper">Ask</Button>
      </form>

      {question && <Answer key={question.asked} question={question.text} openAt={openAt} />}

      {found && (
        <>
          {found.notes.map(card)}
          {found.error && <p className="typed text-sm text-(--danger)">{found.error}</p>}
          {!found.error && !found.notes.length && <p className="caps">No note matches. Press Ask to put it as a question.</p>}
        </>
      )}

      <div hidden={!showTimeline} className="flex flex-col gap-4">
        {timeline.notes.map(card)}
        {timeline.error && <p className="typed text-sm text-(--danger)">{timeline.error}</p>}
        {!timeline.notes.length && !timeline.loading && !timeline.error && <p className="caps">Nothing kept yet. Write the first one above.</p>}
        {timeline.more && (
          <Button variant="paper" className="self-start" disabled={timeline.loading} onClick={() => void timeline.load()}>
            Older notes
          </Button>
        )}
      </div>
    </div>
  );
}

// Every note, newest first, a page at a time, shared by the list and the note view.

import { useCallback, useEffect, useRef, useState } from "react";

import { api, messageOf, type Note } from "./api";

const PAGE = 30;
// An AI title arrives a few seconds after capture.
const TITLE_CHECKS_MS = [3000, 4000, 8000, 15000];

export function useTimeline() {
  const [notes, setNotes] = useState<Note[]>([]);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const count = useRef(0);
  count.current = notes.length;

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const page = await api<{ notes: Note[]; total: number }>(`/notes?limit=${PAGE}&offset=${count.current}`);
      // A capture since the last page shifts every offset by one; skip what is already shown.
      setNotes((shown) => [...shown, ...page.notes.filter((n) => !shown.some((s) => s.id === n.id))]);
      setMore(count.current + page.notes.length < page.total);
    } catch (failure) {
      setError(messageOf(failure));
      setMore(true);
    } finally {
      setLoading(false);
    }
  }, []);

  const started = useRef(false);
  useEffect(() => {
    if (!started.current) void load();
    started.current = true;
  }, [load]);

  const replace = useCallback((note: Note) => setNotes((shown) => shown.map((s) => (s.id === note.id ? note : s))), []);
  const remove = useCallback((id: string) => setNotes((shown) => shown.filter((s) => s.id !== id)), []);

  const add = useCallback(
    async (note: Note) => {
      // Keeping the same text twice returns the note that is already there.
      setNotes((shown) => (shown.some((s) => s.id === note.id) ? shown : [note, ...shown]));
      if (note.ai_title) return;
      for (const wait of TITLE_CHECKS_MS) {
        await new Promise((resolve) => setTimeout(resolve, wait));
        const fresh = await api<Note>(`/notes/${note.id}`).catch(() => null);
        if (!fresh) return;
        if (fresh.ai_title) return replace(fresh);
      }
    },
    [replace],
  );

  return { notes, more, loading, error, load, add, replace, remove };
}
export type Timeline = ReturnType<typeof useTimeline>;

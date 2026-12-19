// Login, the router, and the two columns. Views live in the URL's fragment, so the back button
// works and a note has an address.

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { Home } from "./components/Home";
import { Login } from "./components/Login";
import { NoteView } from "./components/NoteView";
import { Settings } from "./components/Settings";
import { api, ApiError, messageOf, whenLoggedOut } from "./lib/api";
import { useTimeline } from "./lib/timeline";

export interface Source {
  id: string;
  quote: string;
}

const route = () => {
  const [, view = "", id = ""] = location.hash.split("/");
  return { view, noteId: view === "note" ? id : "" };
};

export function App() {
  const [session, setSession] = useState<"checking" | "out" | "in">("checking");
  const [message, setMessage] = useState("");

  const logOut = useCallback((why = "") => {
    setMessage(why);
    setSession("out");
  }, []);

  useEffect(() => {
    // Wakes a scaled-to-zero server while the owner is still typing.
    fetch("/health").catch(() => {});
    api("/auth/me").then(
      () => setSession("in"),
      (error) => logOut(error instanceof ApiError && error.status === 401 ? "" : messageOf(error)),
    );
  }, [logOut]);

  useEffect(() => {
    whenLoggedOut(() => setSession((now) => (now === "in" ? (setMessage("Your session ended. Log in again."), "out") : now)));
  }, []);

  if (session === "checking") return null;
  if (session === "out") return <Login message={message} onLogin={() => setSession("in")} />;
  return <Book onLogout={() => logOut()} />;
}

function Book({ onLogout }: { onLogout: () => void }) {
  const [{ view, noteId }, setRoute] = useState(route);
  const [source, setSource] = useState<Source | null>(null);
  const [home, setHome] = useState(0); // bumped to empty the search box and show the timeline
  const timeline = useTimeline();
  const pane = useRef<HTMLElement>(null);
  const scroll = useRef(0);
  const reading = Boolean(noteId);

  useEffect(() => {
    const changed = () => {
      const next = route();
      setSource((now) => (now && now.id === next.noteId ? now : null));
      setRoute(next);
    };
    window.addEventListener("hashchange", changed);
    return () => window.removeEventListener("hashchange", changed);
  }, []);

  const wasReading = useRef(reading);
  useLayoutEffect(() => {
    if (reading) window.scrollTo(0, 0);
    else if (wasReading.current) window.scrollTo(0, scroll.current);
    if (!reading) scroll.current = 0;
    wasReading.current = reading;
    if (pane.current) pane.current.scrollTop = 0;
  }, [reading, noteId]);

  // On a phone the note replaces the page, so the page's position is kept for the way back.
  useEffect(() => {
    if (reading) return;
    const remember = () => (scroll.current = window.scrollY);
    window.addEventListener("scroll", remember, { passive: true });
    return () => window.removeEventListener("scroll", remember);
  }, [reading]);

  const openAt = useCallback((id: string, quote: string) => {
    setSource({ id, quote });
    location.hash = `#/note/${id}`;
  }, []);

  return (
    <div className={`book ${reading ? "reading" : ""}`}>
      <main className="main">
        <header className="flex items-center justify-between px-4 pb-3 pt-[calc(12px+env(safe-area-inset-top))]">
          <a href="#/" className="text-[22px] font-semibold italic" onClick={() => setHome((n) => n + 1)}>
            Second Brain
          </a>
          <a href="#/settings" className="caps py-2">Settings</a>
        </header>
        <div hidden={view === "settings"}>
          <Home timeline={timeline} current={noteId} reset={home} openAt={openAt} />
        </div>
        {view === "settings" && <Settings onLogout={onLogout} />}
      </main>
      <section className="pane" ref={pane} aria-label="Note">
        {noteId ? (
          <NoteView key={noteId} id={noteId} source={source} onChange={timeline.replace} onDelete={(id) => {
            timeline.remove(id);
            location.hash = "#/";
          }} />
        ) : (
          <p className="caps px-6 py-4">A note or a source you open appears here.</p>
        )}
      </section>
    </div>
  );
}

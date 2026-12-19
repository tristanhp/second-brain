// The capture box. What is typed is kept on the device until the server has the note, so a
// closed app or a failed save loses nothing.

import { useRef, useState } from "react";

import { api, messageOf, type Note } from "../lib/api";
import { Button } from "./paper/button";
import { Textarea } from "./paper/input";

const DRAFT = "draft";

export function Capture({ onKept }: { onKept: (note: Note) => void }) {
  const [text, setText] = useState(() => localStorage.getItem(DRAFT) ?? "");
  const [status, setStatus] = useState({ text: "", failed: false });
  const [busy, setBusy] = useState(false);
  const latest = useRef(text);
  const file = useRef<HTMLInputElement>(null);

  const write = (value: string) => {
    latest.current = value;
    setText(value);
    if (value) localStorage.setItem(DRAFT, value);
    else localStorage.removeItem(DRAFT);
  };

  async function save(request: () => Promise<Note>) {
    setBusy(true);
    setStatus({ text: "Keeping…", failed: false });
    try {
      onKept(await request());
      setStatus({ text: "Kept.", failed: false });
      return true;
    } catch (error) {
      setStatus({ text: `Not kept: ${messageOf(error)}`, failed: true });
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function keep() {
    const content = text;
    if (!content.trim() || busy) return;
    const kept = await save(() => api<Note>("/notes", { method: "POST", json: { content } }));
    // More may have been typed while it was saving; only what was sent is cleared.
    if (kept && latest.current === content) write("");
  }

  return (
    <section>
      <Textarea
        aria-label="New note"
        placeholder="Write a thought, paste a note or a link"
        value={text}
        onChange={(e) => {
          write(e.target.value);
          setStatus({ text: "", failed: false });
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) void keep();
        }}
      />
      <div className="mt-3 flex flex-wrap items-center gap-4">
        <Button disabled={busy} onClick={() => void keep()}>Keep</Button>
        <Button variant="ghost" onClick={() => file.current?.click()}>Add a .md file</Button>
        <p role="status" className={`typed text-sm ${status.failed ? "text-(--danger)" : "text-(--ink-muted)"}`}>{status.text}</p>
        <input
          ref={file}
          type="file"
          accept=".md,.markdown,text/markdown"
          hidden
          onChange={async (e) => {
            const input = e.currentTarget;
            const chosen = input.files?.[0];
            if (!chosen) return;
            const form = new FormData();
            form.append("file", chosen);
            await save(() => api<Note>("/notes/upload", { method: "POST", form }));
            input.value = "";
          }}
        />
      </div>
    </section>
  );
}

// One note: read it, edit it, go back to an earlier version, or delete it.

import { useEffect, useState, type ReactNode } from "react";

import type { Source } from "../App";
import { api, ApiError, messageOf, type Note, type Version } from "../lib/api";
import { day, isWebLink, time, titleOf } from "../lib/format";
import { Markdown } from "./Markdown";
import { AiMark } from "./NoteCard";
import { Badge } from "./paper/badge";
import { Button } from "./paper/button";
import { Card } from "./paper/card";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "./paper/dialog";
import { Input, Label, Textarea } from "./paper/input";

interface Props {
  id: string;
  source: Source | null;
  onChange: (note: Note) => void;
  onDelete: (id: string) => void;
}

interface Fields {
  title: string | null;
  content: string;
  tags: string[];
  source_url: string | null;
}

const Frame = ({ children }: { children: ReactNode }) => (
  <div className="column">
    <a href="#/" className="back caps">← Back</a>
    {children}
  </div>
);

export function NoteView({ id, source, onChange, onDelete }: Props) {
  const [note, setNote] = useState<Note | null>(null);
  const [error, setError] = useState("");
  const [mode, setMode] = useState<"read" | "edit" | "history">("read");

  useEffect(() => {
    api<Note>(`/notes/${id}`).then(setNote, (failure) => setError(messageOf(failure)));
  }, [id]);
  // A source opened from an answer shows the note, whatever was on screen.
  useEffect(() => {
    if (source) setMode("read");
  }, [source]);

  if (!note) return <Frame><p className="caps">{error || "Opening…"}</p></Frame>;

  const changed = (fresh: Note) => {
    setNote(fresh);
    onChange(fresh);
    setMode("read");
  };

  return (
    <Frame>
      <Card ruled className="px-5 py-4">
        <p className="caps border-b-2 border-(--margin) pb-2">
          {day(note.created_at)} · {time(note.created_at)} · {note.kind}
          {mode !== "read" && ` · ${mode === "edit" ? "editing" : "history"}`}
        </p>
        {mode === "edit" ? (
          <Editor note={note} onSaved={changed} onCancel={() => setMode("read")} onDeleted={() => onDelete(id)} onConflict={setNote} />
        ) : (
          <>
            <h1 className="mt-3 text-[26px] font-semibold leading-tight text-balance">
              {titleOf(note)}
              {!note.title && note.ai_title && <AiMark />}
            </h1>
            {note.tags.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-2">
                {note.tags.map((tag) => <Badge key={tag} tape="ink">{tag}</Badge>)}
              </div>
            )}
            <div className="mt-3 flex flex-wrap items-center gap-3">
              {mode === "read" ? (
                <>
                  <Button size="sm" variant="paper" onClick={() => setMode("edit")}>Edit</Button>
                  <Button size="sm" variant="ghost" onClick={() => setMode("history")}>
                    {note.version === 1 ? "History" : `${note.version} versions`}
                  </Button>
                </>
              ) : (
                <Button size="sm" variant="ghost" onClick={() => setMode("read")}>Back to the note</Button>
              )}
            </div>
            {mode === "read" ? (
              <div className="mt-4">
                {note.source_url && isWebLink(note.source_url) && (
                  <p className="mb-3"><a className="plain" href={note.source_url} target="_blank" rel="noopener noreferrer">{note.source_url}</a></p>
                )}
                <Markdown source={note.content} quote={source?.id === id ? source.quote : undefined} />
              </div>
            ) : (
              <History note={note} onRestored={changed} />
            )}
          </>
        )}
      </Card>
    </Frame>
  );
}

interface EditorProps {
  note: Note;
  onSaved: (note: Note) => void;
  onCancel: () => void;
  onDeleted: () => void;
  onConflict: (current: Note) => void;
}

function Editor({ note, onSaved, onCancel, onDeleted, onConflict }: EditorProps) {
  // The box shows the title in use. Leaving the AI's there keeps it the AI's.
  const [title, setTitle] = useState(note.title ?? note.ai_title ?? "");
  const [content, setContent] = useState(note.content);
  const [tags, setTags] = useState(note.tags.join(", "));
  const [url, setUrl] = useState(note.source_url ?? "");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  const typed = (): Fields => {
    const given = title.trim();
    const untouched = !note.title && given === (note.ai_title ?? "");
    return {
      title: untouched ? null : given || null,
      content,
      tags: tags.split(",").map((t) => t.trim()).filter(Boolean),
      source_url: note.kind === "link" ? url.trim() : note.source_url,
    };
  };

  async function save() {
    const { source_url, ...fields } = typed();
    setBusy(true);
    setProblem("");
    try {
      const json = { ...fields, url: source_url, kind: note.kind, base_version: note.version };
      onSaved(await api<Note>(`/notes/${note.id}`, { method: "PUT", json }));
    } catch (failure) {
      setBusy(false);
      if (failure instanceof ApiError && failure.status === 409 && failure.body?.current) {
        onConflict(failure.body.current);
        setProblem("This note changed elsewhere since you opened it. Your text is below; History has the other version. Save again to replace it.");
      } else setProblem(`Not saved: ${messageOf(failure)}`);
    }
  }

  return (
    <form
      className="mt-4 flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <div>
        <Label htmlFor="title">Title</Label>
        <Input id="title" value={title} onChange={(e) => setTitle(e.target.value)} />
      </div>
      {note.kind === "link" && (
        <div>
          <Label htmlFor="url">Link</Label>
          <Input id="url" type="url" value={url} onChange={(e) => setUrl(e.target.value)} />
        </div>
      )}
      <Textarea className="edit min-h-[45vh]" aria-label="Note text" value={content} onChange={(e) => setContent(e.target.value)} />
      <div>
        <Label htmlFor="tags">Tags, separated by commas</Label>
        <Input id="tags" value={tags} onChange={(e) => setTags(e.target.value)} />
      </div>
      <div className="flex flex-wrap items-center gap-4">
        <Button type="submit" disabled={busy}>Save</Button>
        <Button type="button" variant="paper" onClick={onCancel}>Cancel</Button>
        <DeleteDialog id={note.id} onDeleted={onDeleted} />
      </div>
      <p role="alert" className="typed text-sm text-(--danger)">{problem}</p>
    </form>
  );
}

function DeleteDialog({ id, onDeleted }: { id: string; onDeleted: () => void }) {
  const [problem, setProblem] = useState("");
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button type="button" variant="ghost" className="!text-(--danger)">Delete note</Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete this note?</DialogTitle>
          <DialogDescription>It leaves the timeline, search and answers.</DialogDescription>
        </DialogHeader>
        <p role="alert" className="typed text-sm text-(--danger)">{problem}</p>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="paper">Keep it</Button>
          </DialogClose>
          <Button
            variant="danger"
            onClick={async () => {
              try {
                await api(`/notes/${id}`, { method: "DELETE" });
                onDeleted();
              } catch (error) {
                setProblem(`Not deleted: ${messageOf(error)}`);
              }
            }}
          >
            Delete
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function History({ note, onRestored }: { note: Note; onRestored: (note: Note) => void }) {
  const [versions, setVersions] = useState<Version[]>([]);
  const [open, setOpen] = useState(0);
  const [problem, setProblem] = useState("");

  useEffect(() => {
    api<Version[]>(`/notes/${note.id}/versions`).then(setVersions, (failure) => setProblem(messageOf(failure)));
  }, [note.id]);

  return (
    <div className="mt-4">
      <p role="alert" className="typed text-sm text-(--danger)">{problem}</p>
      {versions.map((version) => (
        <div key={version.version} className="border-b border-dashed border-(--edge) py-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p>Version {version.version}{version.version === note.version && " (current)"}</p>
              <p className="caps">{day(version.created_at)}, {time(version.created_at)}, by {version.author}</p>
            </div>
            <div className="flex gap-3">
              <Button size="sm" variant="ghost" onClick={() => setOpen(open === version.version ? 0 : version.version)}>View</Button>
              {version.version !== note.version && (
                <Button
                  size="sm"
                  variant="paper"
                  onClick={async () => {
                    try {
                      onRestored(await api<Note>(`/notes/${note.id}/restore`, { method: "POST", json: { version: version.version } }));
                    } catch (error) {
                      setProblem(`Not restored: ${messageOf(error)}`);
                    }
                  }}
                >
                  Restore
                </Button>
              )}
            </div>
          </div>
          {open === version.version && (
            <div className="mt-3">
              {version.title && <h3 className="font-semibold">{version.title}</h3>}
              <Markdown source={version.content} />
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

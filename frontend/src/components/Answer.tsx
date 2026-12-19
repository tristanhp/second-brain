// A question and its answer: statements, each with numbered quotes that open the source.

import { useEffect, useState } from "react";

import { ask, messageOf, type AskResult, type Citation } from "../lib/api";
import { day, titleOf } from "../lib/format";
import { NoteCard } from "./NoteCard";
import { Card, CardHeader, CardTitle } from "./paper/card";

const STEPS: Record<string, string> = {
  analyzing: "Reading the question",
  searching: "Looking through your notes",
  writing: "Writing the answer",
  checking: "Checking the quotes",
};
const NOTHING = {
  no_match: "Nothing in your notes is close to this question.",
  not_answerable: "Your notes come near this, but don't answer it.",
  unverified: "An answer was written, but its quotes could not be found in the notes, so it isn't shown.",
};

interface Props {
  question: string;
  openAt: (id: string, quote: string) => void;
}

export function Answer({ question, openAt }: Props) {
  const [step, setStep] = useState("Asking");
  const [result, setResult] = useState<AskResult | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const stop = new AbortController();
    ask(question, (s) => setStep(STEPS[s] ?? s), stop.signal).then(setResult, (failure) => {
      if (!stop.signal.aborted) setError(messageOf(failure));
    });
    return () => stop.abort();
  }, [question]);

  const from = result?.plan.date_from;
  const to = result?.plan.date_to;

  return (
    <div className="flex flex-col gap-4" aria-live="polite">
      <Card ruled>
        <CardHeader>
          <p className="caps">Asked</p>
          <CardTitle>{question}</CardTitle>
        </CardHeader>
        <div className="px-6 py-4">
          {!result && !error && <p className="caps">{step}…</p>}
          {error && <p className="typed text-sm text-(--danger)">{error}</p>}
          {(from || to) && <p className="caps mb-3">Looked at{from && ` from ${day(from)}`}{to && ` to ${day(to)}`}</p>}
          {result?.outcome === "not_found" && <p>{NOTHING[result.reason!]}</p>}
          {result?.outcome === "list" && (
            <p className="caps">
              {result.total === 1 ? "1 note" : `${result.total} notes`}
              {result.total! > result.notes.length && `, the newest ${result.notes.length} shown`}
            </p>
          )}
          {result && (result.outcome === "answered" || result.outcome === "partial") && <Statements result={result} openAt={openAt} />}
        </div>
      </Card>
      {result?.outcome === "list" && result.notes.map((note) => <NoteCard key={note.id} note={note} />)}
    </div>
  );
}

function Statements({ result, openAt }: { result: AskResult; openAt: Props["openAt"] }) {
  const [active, setActive] = useState(-1);
  const sources: Citation[] = [];
  const numbered = result.statements.map((statement) => ({
    text: statement.text,
    marks: statement.citations.map((citation) => {
      const i = sources.findIndex((s) => s.note.id === citation.note.id && s.quote === citation.quote);
      return i < 0 ? sources.push(citation) - 1 : i;
    }),
  }));
  const open = (i: number) => {
    setActive(i);
    openAt(sources[i].note.id, sources[i].quote);
  };

  return (
    <>
      {numbered.map((statement, n) => (
        <p key={n} className="mb-3 text-[18px]">
          {statement.text}
          {statement.marks.map((i) => (
            <sup key={i}>
              <button type="button" aria-label={`Source ${i + 1}`} data-source={i} onClick={() => open(i)} className={`typed ml-1 inline-block min-w-6 cursor-pointer rounded-[3px] px-1.5 py-0.5 text-[13px] leading-4 font-bold text-(--pen) ${i === active ? "bg-(--highlight)" : ""}`}>
                {i + 1}
              </button>
            </sup>
          ))}
        </p>
      ))}
      {result.outcome === "partial" && <p className="caps mb-3">Part of the answer was left out: its quote could not be verified.</p>}
      <ol className="sources mt-5 list-decimal border-t border-dashed border-(--edge) pl-5 pt-3 text-[15px]">
        {sources.map((source, i) => (
          <li key={i} className="mb-3">
            <button type="button" className="inline-block w-full cursor-pointer align-top text-left" onClick={() => open(i)}>
              <q className={i === active ? "bg-(--highlight)" : ""}>{source.quote}</q>
              <span className="caps mt-1 block underline">{titleOf(source.note)}, {day(source.note.created_at)}</span>
            </button>
          </li>
        ))}
      </ol>
    </>
  );
}

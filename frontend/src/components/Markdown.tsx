import { useLayoutEffect, useRef } from "react";

import { highlight } from "../lib/highlight";
import { markdown } from "../lib/markdown";

/** Note text, built as DOM nodes; a quote to show is marked and scrolled to. */
export function Markdown({ source, quote }: { source: string; quote?: string }) {
  const root = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    root.current!.replaceChildren(...markdown(source));
    if (quote) highlight(root.current!, quote)?.scrollIntoView({ block: "center" });
  }, [source, quote]);
  return <div className="text" ref={root} />;
}

// Finds a verified quote in a rendered note and marks it. The server checks quotes against the
// markdown source, and the page shows it rendered, so the two are compared on letters and
// digits only: list markers, emphasis, line breaks and typographic quotes then don't matter.

// Works on the rendered DOM.
import { h, markdown } from "./markdown";

const SIGNIFICANT = /[\p{L}\p{N}]/u;

function letters(text: string, visit: (char: string, offset: number, length: number) => void) {
  let offset = 0;
  for (const char of text) {
    if (SIGNIFICANT.test(char)) for (const lower of char.toLowerCase()) visit(lower, offset, char.length);
    offset += char.length;
  }
}

/** Wraps the quote in <mark> elements and returns the first one, or null if it isn't there. */
export function highlight(root: Element, quote: string): HTMLElement | undefined {
  let needle = "";
  letters(h("div", null, markdown(quote)).textContent ?? "", (char) => (needle += char));
  if (!needle) return undefined;

  let haystack = "";
  const places: { node: Text; offset: number; end: number }[] = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode as Text;
    letters(node.data, (char, offset, length) => {
      haystack += char;
      // One entry per UTF-16 unit of the haystack, which is what indexOf counts in.
      for (let unit = 0; unit < char.length; unit += 1) places.push({ node, offset, end: offset + length });
    });
  }

  const at = haystack.indexOf(needle);
  if (at < 0) return undefined;
  const spans = new Map<Text, { from: number; to: number }>();
  for (const { node, offset, end } of places.slice(at, at + needle.length)) {
    const span = spans.get(node) ?? { from: offset, to: end };
    span.to = end;
    spans.set(node, span);
  }
  // Punctuation between two marked text nodes stays marked: each node but the ends is whole.
  const entries = [...spans];
  return entries
    .map(([node, { from, to }], i) => {
      const range = document.createRange();
      range.setStart(node, i === 0 ? from : 0);
      range.setEnd(node, i === entries.length - 1 ? to : node.length);
      const mark = h("mark");
      range.surroundContents(mark);
      return mark;
    })
    .at(0);
}

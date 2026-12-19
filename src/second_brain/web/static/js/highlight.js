// Finds a verified quote in a rendered note and marks it. The server checks quotes against the
// markdown source, and the page shows it rendered, so the two are compared on letters and
// digits only: list markers, emphasis, line breaks and typographic quotes then don't matter.

import { h } from "./dom.js";
import { markdown } from "./markdown.js";

const SIGNIFICANT = /[\p{L}\p{N}]/u;

function letters(text, visit) {
  let offset = 0;
  for (const char of text) {
    if (SIGNIFICANT.test(char)) for (const lower of char.toLowerCase()) visit(lower, offset, char.length);
    offset += char.length;
  }
}

/** Wraps the quote in <mark> elements and returns the first one, or null if it isn't there. */
export function highlight(root, quote) {
  let needle = "";
  letters(h("div", null, markdown(quote)).textContent, (char) => (needle += char));
  if (!needle) return null;

  let haystack = "";
  const places = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    letters(node.data, (char, offset, length) => {
      haystack += char;
      // One entry per UTF-16 unit of the haystack, which is what indexOf counts in.
      for (let unit = 0; unit < char.length; unit += 1) places.push({ node, offset, end: offset + length });
    });
  }

  const at = haystack.indexOf(needle);
  if (at < 0) return null;
  const spans = new Map();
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

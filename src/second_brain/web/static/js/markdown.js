// A small markdown renderer for note text, which is untrusted: it builds elements and text
// nodes and never parses HTML. Headings, lists, quotes, code, emphasis and links are shown;
// anything else, tables and images included, stays as the text that was typed.

import { externalLink, h } from "./dom.js";

const FENCE = /^\s*(```|~~~)/;
const HEADING = /^(#{1,6})\s+(.*)$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const QUOTE = /^\s*>\s?/;
const TABLE = /^\s*\|/;

// One alternative per inline construct. Each is bounded by its closing mark, so a stray
// `*` or `[` costs one failed attempt and no more.
const INLINE =
  /`([^`\n]+)`|\*\*([^\n]+?)\*\*|(?<![\w*])\*([^\s*][^*\n]*)\*(?![\w*])|(?<!\w)_([^\s_][^_\n]*)_(?!\w)|(?<!!)\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>()]*[^\s<>().,;:!?'"])/g;

function inline(text) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    out.push(text.slice(last, m.index));
    const [, code, bold, star, under, label, target, bare] = m;
    if (code !== undefined) out.push(h("code", null, code));
    else if (bold !== undefined) out.push(h("strong", null, inline(bold)));
    else if (star !== undefined || under !== undefined) out.push(h("em", null, inline(star ?? under)));
    else if (target !== undefined) out.push(externalLink(target, label));
    else out.push(externalLink(bare));
    last = m.index + m[0].length;
  }
  out.push(text.slice(last));
  return out;
}

/** Lines of one paragraph, keeping the breaks the writer typed. */
function broken(lines) {
  return lines.flatMap((line, i) => (i ? [h("br"), ...inline(line)] : inline(line)));
}

function list(lines, start) {
  const [, indent, marker] = lines[start].match(ITEM);
  const ordered = /\d/.test(marker);
  const node = h(ordered ? "ol" : "ul", ordered ? { start: parseInt(marker, 10) } : null);
  let i = start;
  while (i < lines.length) {
    const item = lines[i].match(ITEM);
    const depth = item?.[1].length;
    if (item && depth === indent.length && /\d/.test(item[2]) === ordered) {
      node.append(h("li", null, inline(item[3])));
      i += 1;
    } else if (item && depth > indent.length && node.lastChild) {
      const [child, next] = list(lines, i);
      node.lastChild.append(child);
      i = next;
    } else if (!item && /^\s+\S/.test(lines[i]) && node.lastChild) {
      node.lastChild.append(" ", ...inline(lines[i].trim()));
      i += 1;
    } else break;
  }
  return [node, i];
}

const startsBlock = (line) =>
  FENCE.test(line) || HEADING.test(line) || RULE.test(line) || ITEM.test(line) || QUOTE.test(line) || TABLE.test(line);

export function markdown(source, depth = 0) {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
    } else if (FENCE.test(line)) {
      const fence = line.match(FENCE)[1];
      const code = [];
      for (i += 1; i < lines.length && !lines[i].trim().startsWith(fence); i += 1) code.push(lines[i]);
      i += 1;
      out.push(h("pre", null, h("code", null, code.join("\n"))));
    } else if (HEADING.test(line)) {
      const [, hashes, text] = line.match(HEADING);
      out.push(h(hashes.length < 3 ? "h3" : "h4", null, inline(text)));
      i += 1;
    } else if (RULE.test(line)) {
      out.push(h("hr"));
      i += 1;
    } else if (ITEM.test(line)) {
      const [node, next] = list(lines, i);
      out.push(node);
      i = next;
    } else if (QUOTE.test(line) && depth < 3) {
      const quoted = [];
      for (; i < lines.length && QUOTE.test(lines[i]); i += 1) quoted.push(lines[i].replace(QUOTE, ""));
      out.push(h("blockquote", null, markdown(quoted.join("\n"), depth + 1)));
    } else if (TABLE.test(line)) {
      const rows = [];
      for (; i < lines.length && TABLE.test(lines[i]); i += 1) rows.push(lines[i]);
      out.push(h("p", { class: "lines" }, rows.join("\n")));
    } else {
      const paragraph = [line];
      for (i += 1; i < lines.length && lines[i].trim() && !startsBlock(lines[i]); i += 1) paragraph.push(lines[i]);
      out.push(h("p", null, broken(paragraph)));
    }
  }
  return out;
}

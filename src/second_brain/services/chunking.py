"""Markdown-heading chunker with a size cap.

A note is split on headings. A section longer than the cap is split again at paragraph
boundaries, then at sentences, then by characters as a last resort. There is no overlap.
A short note is a single chunk, so short notes are always retrieved whole.
"""

import math
import re
from dataclasses import dataclass

MAX_CHUNK_TOKENS = 400

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_CHARS_PER_TOKEN = 4


def count_tokens(text: str) -> int:
    """A conservative token estimate. Step 4 replaces it with the reranker's tokenizer."""
    return math.ceil(len(text) / _CHARS_PER_TOKEN)


@dataclass(frozen=True)
class Chunk:
    heading_path: str
    text: str


def embedding_text(title: str, chunk: Chunk) -> str:
    """What is embedded for a chunk: titles and heading path, a blank line, then the text.

    The stored `text` stays the raw chunk, for display and for checking quotes.
    """
    context = " > ".join(part for part in (title, chunk.heading_path) if part)
    return f"{context}\n\n{chunk.text}" if context else chunk.text


def chunk_markdown(content: str, *, max_tokens: int = MAX_CHUNK_TOKENS) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading_path, body in _sections(content):
        chunks.extend(Chunk(heading_path, piece) for piece in _split(body, max_tokens))
    return chunks


def _sections(content: str) -> list[tuple[str, str]]:
    """Split into (heading path, body) pairs, skipping sections with no body."""
    sections: list[tuple[str, str]] = []
    stack: list[tuple[int, str]] = []
    lines: list[str] = []
    in_fence = False

    def flush() -> None:
        body = "\n".join(lines).strip()
        if body:
            sections.append((" > ".join(title for _, title in stack), body))
        lines.clear()

    for line in content.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        match = None if in_fence else _HEADING.match(line)
        if match is None:
            lines.append(line)
            continue
        flush()
        level, title = len(match.group(1)), match.group(2).strip()
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
    flush()
    return sections


def _split(body: str, max_tokens: int) -> list[str]:
    if count_tokens(body) <= max_tokens:
        return [body]
    pieces: list[str] = []
    for paragraph in _PARAGRAPH_BREAK.split(body):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if count_tokens(paragraph) <= max_tokens:
            pieces.append(paragraph)
        else:
            pieces.extend(_split_long(paragraph, max_tokens))
    return _pack(pieces, max_tokens)


def _split_long(paragraph: str, max_tokens: int) -> list[str]:
    """Split one oversized paragraph at sentences, then by characters."""
    limit = max_tokens * _CHARS_PER_TOKEN
    out: list[str] = []
    for sentence in _SENTENCE_END.split(paragraph):
        while len(sentence) > limit:
            out.append(sentence[:limit])
            sentence = sentence[limit:]
        if sentence:
            out.append(sentence)
    return out


def _pack(pieces: list[str], max_tokens: int) -> list[str]:
    """Greedily join consecutive pieces while they fit, keeping paragraph breaks."""
    packed: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}\n\n{piece}" if current else piece
        if current and count_tokens(candidate) > max_tokens:
            packed.append(current)
            current = piece
        else:
            current = candidate
    if current:
        packed.append(current)
    return packed

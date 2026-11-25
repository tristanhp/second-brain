"""Markdown-heading chunker with a size cap.

A note is split on headings. A section longer than the cap is split again at paragraph
boundaries, then at sentences, then wherever it can be cut. There is no overlap. A short
note is a single chunk, so short notes are always retrieved whole.

The cap covers what is embedded and reranked, titles and heading path included, counted in
the reranker's tokens (the `count_tokens` the caller passes in).
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

MAX_CHUNK_TOKENS = 400
# A body always gets at least this much, however long its titles are.
_MIN_BODY_TOKENS = 50
# The tokenizer counts a very long unbroken run (a hash, base64) as a single token, so
# size is also bounded in characters. Prose is around 4 to 5 characters per token.
_MAX_CHARS_PER_TOKEN = 8

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

TokenCounter = Callable[[str], int]
Fits = Callable[[str], bool]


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


def chunk_markdown(
    content: str,
    count_tokens: TokenCounter,
    *,
    title: str = "",
    max_tokens: int = MAX_CHUNK_TOKENS,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading_path, body in _sections(content):
        context = embedding_text(title, Chunk(heading_path, ""))
        budget = max(max_tokens - count_tokens(context), min(_MIN_BODY_TOKENS, max_tokens))

        def fits(piece: str, budget: int = budget) -> bool:
            return len(piece) <= budget * _MAX_CHARS_PER_TOKEN and count_tokens(piece) <= budget

        chunks.extend(Chunk(heading_path, piece) for piece in _split(body, fits))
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


def _split(body: str, fits: Fits) -> list[str]:
    if fits(body):
        return [body]
    pieces: list[str] = []
    for paragraph in _PARAGRAPH_BREAK.split(body):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if fits(paragraph):
            pieces.append(paragraph)
        else:
            for sentence in _SENTENCE_END.split(paragraph):
                pieces.extend(_halve(sentence.strip(), fits))
    return _pack(pieces, fits)


def _halve(piece: str, fits: Fits) -> list[str]:
    """Cut an oversized sentence near its middle, at whitespace if there is any."""
    if not piece:
        return []
    if fits(piece) or len(piece) == 1:
        return [piece]
    middle = len(piece) // 2
    cut = max(piece.rfind(" ", 0, middle + 1), piece.rfind("\n", 0, middle + 1))
    if cut <= 0:
        cut = middle
    return _halve(piece[:cut].strip(), fits) + _halve(piece[cut:].strip(), fits)


def _pack(pieces: list[str], fits: Fits) -> list[str]:
    """Greedily join consecutive pieces while they fit, keeping paragraph breaks."""
    packed: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}\n\n{piece}" if current else piece
        if current and not fits(candidate):
            packed.append(current)
            current = piece
        else:
            current = candidate
    if current:
        packed.append(current)
    return packed

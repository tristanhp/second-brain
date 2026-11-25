from second_brain.config import Settings
from second_brain.services.chunking import Chunk, chunk_markdown, embedding_text
from second_brain.services.rerank import load_token_counter

count_tokens = load_token_counter(Settings())


def test_short_note_is_one_chunk() -> None:
    assert chunk_markdown("buy oat milk and call Inès", count_tokens) == [
        Chunk("", "buy oat milk and call Inès")
    ]


def test_splits_on_headings_and_tracks_the_path() -> None:
    content = "intro\n\n# Plan\nA\n\n## Risks\nB\n\n## Owners\nC\n\n# Notes\nD"

    assert chunk_markdown(content, count_tokens) == [
        Chunk("", "intro"),
        Chunk("Plan", "A"),
        Chunk("Plan > Risks", "B"),
        Chunk("Plan > Owners", "C"),
        Chunk("Notes", "D"),
    ]


def test_headings_without_a_body_make_no_chunk() -> None:
    assert chunk_markdown("# Empty\n\n# Full\ntext", count_tokens) == [Chunk("Full", "text")]


def test_hash_lines_inside_code_fences_are_not_headings() -> None:
    content = "# Setup\n```bash\n# install\nuv sync\n```"

    chunks = chunk_markdown(content, count_tokens)

    assert [c.heading_path for c in chunks] == ["Setup"]
    assert "# install" in chunks[0].text


def test_long_section_splits_at_paragraphs_under_the_cap() -> None:
    paragraphs = [f"paragraph {i} " + " ".join(["word"] * 60) for i in range(10)]
    content = "# Long\n" + "\n\n".join(paragraphs)

    chunks = chunk_markdown(content, count_tokens, max_tokens=100)

    assert len(chunks) > 1
    assert all(count_tokens(c.text) <= 100 for c in chunks)
    assert all(c.heading_path == "Long" for c in chunks)
    # Nothing lost and nothing reordered.
    assert "\n\n".join(c.text for c in chunks) == "\n\n".join(paragraphs)


def test_a_single_huge_paragraph_is_still_capped() -> None:
    chunks = chunk_markdown("x" * 5000, count_tokens, max_tokens=100)

    assert len(chunks) > 1
    assert all(count_tokens(c.text) <= 100 for c in chunks)


def test_the_cap_counts_titles_and_heading_path_too() -> None:
    title = "Halvard Waypoint cutover plan and the risks we accepted"
    content = "# Rollback\n" + "\n\n".join(["one more short paragraph here"] * 60)

    chunks = chunk_markdown(content, count_tokens, title=title, max_tokens=100)

    assert len(chunks) > 1
    assert all(count_tokens(embedding_text(title, c)) <= 100 for c in chunks)


def test_embedding_text_puts_titles_and_path_before_the_raw_chunk() -> None:
    chunk = Chunk("Plan > Risks", "B")

    assert embedding_text("Waypoint cutover", chunk) == "Waypoint cutover > Plan > Risks\n\nB"
    assert embedding_text("", Chunk("", "B")) == "B"

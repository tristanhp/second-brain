import hashlib
import os
from pathlib import Path

import httpx
import pytest

from second_brain.config import Settings
from second_brain.services.rerank import Reranker, RerankerFilesError, fetch_files


def test_onnxruntime_telemetry_is_off() -> None:
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"


async def test_the_real_model_ranks_the_answer_above_an_unrelated_text() -> None:
    reranker = Reranker(Settings())

    relevant, unrelated = await reranker.score(
        "What does error F28 mean on the boiler?",
        [
            "Boiler error F28: ignition failure, no flame was detected.",
            "Lemon tart: blind bake the pastry for twenty minutes.",
        ],
    )

    assert 0.0 <= unrelated < 0.1 < 0.9 < relevant <= 1.0


async def test_scores_come_back_in_the_order_of_the_passages() -> None:
    reranker = Reranker(Settings())
    answer = "Boiler error F28: ignition failure, no flame was detected."
    # Different lengths, over more than one batch, with the answer in the middle.
    passages = ["lemon tart " * n for n in (30, 1, 12, 7, 20)]
    passages.insert(3, answer)

    scores = await reranker.score("What does boiler error F28 mean?", passages)

    assert scores.index(max(scores)) == 3


async def test_a_passage_longer_than_the_model_reads_is_truncated() -> None:
    scores = await Reranker(Settings()).score("boiler", ["boiler " * 2000, "x"])

    assert len(scores) == 2


def test_missing_files_say_how_to_get_them(tmp_path: Path) -> None:
    with pytest.raises(RerankerFilesError, match="fetch-reranker"):
        Reranker(Settings(models_dir=tmp_path))


def _settings(tmp_path: Path, content: bytes) -> Settings:
    digest = hashlib.sha256(content).hexdigest()
    return Settings(
        models_dir=tmp_path, reranker_model_sha256=digest, reranker_tokenizer_sha256=digest
    )


def _client(content: bytes, requests: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=content)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_downloads_the_pinned_revision_once(tmp_path: Path) -> None:
    settings = _settings(tmp_path, b"weights")
    requests: list[httpx.Request] = []

    paths = fetch_files(settings, client=_client(b"weights", requests))
    fetch_files(settings, client=_client(b"weights", requests))

    assert [p.read_bytes() for p in paths] == [b"weights", b"weights"]
    assert len(requests) == 2, "files already present and correct are not downloaded again"
    assert f"/resolve/{settings.reranker_revision}/" in str(requests[0].url)


def test_fetch_rejects_a_file_with_the_wrong_checksum(tmp_path: Path) -> None:
    settings = _settings(tmp_path, b"weights")

    with pytest.raises(RerankerFilesError, match="sha256"):
        fetch_files(settings, client=_client(b"tampered", []))

    assert not [p for p in tmp_path.rglob("*") if p.is_file()]

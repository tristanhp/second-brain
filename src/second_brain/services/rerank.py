"""The local cross-encoder: its pinned files, its tokenizer and its scores.

A small ONNX model run on CPU with `onnxruntime`, no framework on top. It scores a question
against a passage; the score is the sigmoid of the model's logit, from 0 to 1. The same
tokenizer counts tokens for the chunker, so a chunk always fits what the model can read.
"""

import asyncio
import hashlib
from collections.abc import Callable
from pathlib import Path

import httpx
import numpy as np
import onnxruntime
from tokenizers import Tokenizer

from second_brain.config import Settings

# The model reads this many tokens of question plus passage; the rest is cut off.
MAX_INPUT_TOKENS = 512
# A batch is padded to its longest passage, so passages are scored a few at a time,
# shortest first. On the demo vault this is about twice as fast as one batch of 40.
_BATCH = 4
_TOKENIZER_FILE = "tokenizer.json"

TokenCounter = Callable[[str], int]


class RerankerFilesError(Exception):
    """The model files are missing or do not match their checksums."""


def _files(settings: Settings) -> dict[str, str]:
    """Repository path of each file, with its expected sha256."""
    return {
        settings.reranker_model_file: settings.reranker_model_sha256,
        _TOKENIZER_FILE: settings.reranker_tokenizer_sha256,
    }


def _directory(settings: Settings) -> Path:
    return settings.models_dir / "reranker" / settings.reranker_revision


def _local_path(settings: Settings, name: str) -> Path:
    path = _directory(settings) / Path(name).name
    if not path.is_file():
        raise RerankerFilesError(f"{path} is missing; run `uv run sb fetch-reranker`")
    return path


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def fetch_files(settings: Settings, *, client: httpx.Client | None = None) -> list[Path]:
    """Download the pinned files that are not already present and correct.

    Run from the command line and the image build, never while serving requests.
    """
    directory = _directory(settings)
    directory.mkdir(parents=True, exist_ok=True)
    client = client or httpx.Client(follow_redirects=True, timeout=120)
    paths = []
    with client:
        for name, expected in _files(settings).items():
            target = directory / Path(name).name
            paths.append(target)
            if target.is_file() and _sha256(target) == expected:
                continue
            url = (
                f"https://huggingface.co/{settings.reranker_repo}"
                f"/resolve/{settings.reranker_revision}/{name}"
            )
            partial = target.with_name(target.name + ".part")
            with client.stream("GET", url) as response:
                response.raise_for_status()
                with partial.open("wb") as handle:
                    for block in response.iter_bytes():
                        handle.write(block)
            actual = _sha256(partial)
            if actual != expected:
                partial.unlink()
                raise RerankerFilesError(f"{name}: sha256 is {actual}, expected {expected}")
            partial.replace(target)
    return paths


def _tokenizer(settings: Settings) -> Tokenizer:
    tokenizer = Tokenizer.from_file(str(_local_path(settings, _TOKENIZER_FILE)))
    tokenizer.no_padding()
    tokenizer.no_truncation()
    return tokenizer


def load_token_counter(settings: Settings) -> TokenCounter:
    tokenizer = _tokenizer(settings)

    def count_tokens(text: str) -> int:
        return len(tokenizer.encode(text, add_special_tokens=False).ids)

    return count_tokens


class Reranker:
    def __init__(self, settings: Settings) -> None:
        """Load the model. Blocking: do it once, at startup."""
        self.count_tokens = load_token_counter(settings)
        self._tokenizer = _tokenizer(settings)
        self._tokenizer.enable_truncation(MAX_INPUT_TOKENS)
        self._tokenizer.enable_padding()
        self._session = onnxruntime.InferenceSession(
            str(_local_path(settings, settings.reranker_model_file)),
            providers=["CPUExecutionProvider"],
        )
        self._inputs = {node.name for node in self._session.get_inputs()}

    async def score(self, query: str, passages: list[str]) -> list[float]:
        """Relevance of each passage to the query, in order. Runs in a worker thread."""
        if not passages:
            return []
        return await asyncio.to_thread(self._score, query, passages)

    def _score(self, query: str, passages: list[str]) -> list[float]:
        by_length = sorted(range(len(passages)), key=lambda i: len(passages[i]))
        scores = [0.0] * len(passages)
        for start in range(0, len(by_length), _BATCH):
            batch = by_length[start : start + _BATCH]
            for index, score in zip(
                batch, self._score_batch(query, [passages[i] for i in batch]), strict=True
            ):
                scores[index] = score
        return scores

    def _score_batch(self, query: str, passages: list[str]) -> list[float]:
        encodings = self._tokenizer.encode_batch([(query, passage) for passage in passages])
        feed = {
            "input_ids": [e.ids for e in encodings],
            "attention_mask": [e.attention_mask for e in encodings],
            "token_type_ids": [e.type_ids for e in encodings],
        }
        logits = self._session.run(
            None,
            {k: np.array(v, dtype=np.int64) for k, v in feed.items() if k in self._inputs},
        )[0]
        scores = 1.0 / (1.0 + np.exp(-np.asarray(logits, dtype=np.float64).reshape(-1)))
        return [float(score) for score in scores]

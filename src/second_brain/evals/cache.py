"""Model outputs kept in the repo, so retrieval can be measured with no key and no network.

Embeddings are keyed by model and text. AI titles are keyed by the content and URL they are
made from, and the whole file is tied to the title prompt and model: change either and every
title is missing. A missing entry is fetched when a provider is given, and is an error when
none is, which is how CI runs.
"""

import asyncio
import hashlib
import json
from pathlib import Path

import numpy as np

from second_brain.providers.base import ChatModel, Embedder, ProviderError
from second_brain.services.titling import SYSTEM, TitleError, generate_title

_TITLE_TRIES = 3


class CacheMissError(Exception):
    def __init__(self, what: str) -> None:
        super().__init__(
            f"{what} is not in the eval cache. "
            "Run `uv run sb eval retrieval` with MISTRAL_API_KEY set and commit evals/."
        )


def _digest(*parts: str | None) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


class CachedEmbedder:
    """An `Embedder` that answers from the cache file and asks `inner` only for the rest."""

    def __init__(self, path: Path, model: str, inner: Embedder | None) -> None:
        self.model = model
        self._path = path
        self._inner = inner
        self._vectors: dict[str, list[float]] = {}
        self._used: set[str] = set()
        if path.exists():
            with np.load(path) as stored:
                self._vectors = dict(
                    zip(stored["keys"].tolist(), stored["vectors"].tolist(), strict=True)
                )

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_documents([text]))[0]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        keys = [_digest(self.model, text) for text in texts]
        missing = {k: t for k, t in zip(keys, texts, strict=True) if k not in self._vectors}
        if missing:
            if self._inner is None:
                raise CacheMissError(f"The embedding of {next(iter(missing.values()))[:60]!r}")
            fetched = await self._inner.embed_documents(list(missing.values()))
            self._vectors.update(zip(missing, fetched, strict=True))
        self._used.update(keys)
        return [self._vectors[k] for k in keys]

    def save(self) -> None:
        """Write the entries this run used; whatever it did not use is stale."""
        keys = sorted(self._used)
        vectors = np.array([self._vectors[k] for k in keys], dtype=np.float32)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(self._path, keys=np.array(keys), vectors=vectors)


class TitleCache:
    def __init__(self, path: Path, model: str, chat: ChatModel | None) -> None:
        self._path = path
        self._chat = chat
        self._source = {"model": model, "prompt": _digest(SYSTEM)}
        self._titles: dict[str, str] = {}
        self._used: set[str] = set()
        if path.exists():
            stored = json.loads(path.read_text(encoding="utf-8"))
            if stored["source"] == self._source:
                self._titles = stored["titles"]

    async def title(self, content: str, url: str | None) -> str:
        key = _digest(content, url)
        if key not in self._titles:
            if self._chat is None:
                raise CacheMissError(f"The AI title of the note starting {content[:60]!r}")
            self._titles[key] = await self._generate(self._chat, content, url)
        self._used.add(key)
        return self._titles[key]

    @staticmethod
    async def _generate(chat: ChatModel, content: str, url: str | None) -> str:
        # About one reply in a hundred is not valid JSON; the app's job queue retries it too.
        for attempt in range(1, _TITLE_TRIES + 1):
            try:
                return await generate_title(chat, content, url)
            except (ProviderError, TitleError):
                if attempt == _TITLE_TRIES:
                    raise
                await asyncio.sleep(2**attempt)
        raise AssertionError("unreachable")

    def save(self) -> None:
        titles = {key: self._titles[key] for key in sorted(self._used)}
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps({"source": self._source, "titles": titles}, indent=1, ensure_ascii=False)
            + "\n",
            encoding="utf-8",
        )

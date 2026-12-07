"""Deterministic fakes for tests and CI. No network, no key.

The fake embedder derives each vector from word hashes, so texts that share words get
similar vectors. That is enough for retrieval tests to be stable and meaningful, though
it knows nothing of synonyms.
"""

import hashlib
import math
import re

from second_brain.providers.base import EMBEDDING_DIMENSION, ProviderError

_WORD = re.compile(r"\w+")


class FakeEmbedder:
    model = "fake-embed"

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[list[str]] = []

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.fail:
            raise ProviderError("fake embedder set to fail")
        self.calls.append(list(texts))
        return [self._vector(text) for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_documents([text]))[0]

    @staticmethod
    def _vector(text: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIMENSION
        for word in _WORD.findall(text.lower()):
            digest = hashlib.sha256(word.encode()).digest()
            index = int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSION
            vector[index] += 1.0 if digest[4] % 2 else -1.0
        norm = math.sqrt(sum(x * x for x in vector))
        if norm == 0.0:
            vector[0] = 1.0
            return vector
        return [x / norm for x in vector]

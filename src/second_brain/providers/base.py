"""Provider interfaces. Services depend on these, never on a vendor SDK (design rule 4)."""

from typing import Protocol

EMBEDDING_DIMENSION = 1024


class ProviderError(Exception):
    """A model provider failed or was unreachable. The API maps it to a 503."""


class Embedder(Protocol):
    @property
    def model(self) -> str:
        """Identifies the embedding space; stored with every chunk."""
        ...

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed all texts in one batched call, in order. Raises `ProviderError`."""
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Embed a search query. Some models treat queries differently from documents.
        Raises `ProviderError`."""
        ...

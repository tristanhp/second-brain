"""The only module that imports the Mistral SDK (design rule 4)."""

from mistralai.client import Mistral

from second_brain.providers.base import EMBEDDING_DIMENSION, ProviderError

# The API accepts large batches, but token limits per request apply; stay well under.
_BATCH = 64


class MistralEmbedder:
    def __init__(self, api_key: str, model: str = "mistral-embed") -> None:
        self.model = model
        self._client = Mistral(api_key=api_key)

    async def embed_query(self, text: str) -> list[float]:
        # mistral-embed has no separate query mode.
        return (await self.embed_documents([text]))[0]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        try:
            for start in range(0, len(texts), _BATCH):
                response = await self._client.embeddings.create_async(
                    model=self.model, inputs=texts[start : start + _BATCH]
                )
                vectors.extend(list(item.embedding or []) for item in response.data)
        except Exception as exc:  # the SDK raises its own hierarchy plus httpx errors
            raise ProviderError(f"Mistral embeddings failed: {exc}") from exc
        if len(vectors) != len(texts) or any(len(v) != EMBEDDING_DIMENSION for v in vectors):
            raise ProviderError(
                f"Mistral returned unexpected embeddings (wanted {EMBEDDING_DIMENSION} dimensions)"
            )
        return vectors

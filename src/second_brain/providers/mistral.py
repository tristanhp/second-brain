"""The only module that imports the Mistral SDK (design rule 4)."""

from mistralai.client import Mistral

from second_brain.providers.base import EMBEDDING_DIMENSION, ProviderError, Schema

# The API accepts large batches, but token limits per request apply; stay well under.
_BATCH = 64


def _client(api_key: str, timeout_seconds: float) -> Mistral:
    # Without a timeout the SDK waits 5 minutes for a reply.
    return Mistral(api_key=api_key, timeout_ms=int(timeout_seconds * 1000))


class MistralEmbedder:
    def __init__(self, api_key: str, model: str, *, timeout_seconds: float) -> None:
        self.model = model
        self._client = _client(api_key, timeout_seconds)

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


class MistralChat:
    def __init__(self, api_key: str, model: str, *, timeout_seconds: float) -> None:
        self.model = model
        self._client = _client(api_key, timeout_seconds)

    async def structured(self, system: str, user: str, schema: type[Schema]) -> Schema:
        try:
            response = await self._client.chat.parse_async(
                response_format=schema,
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=0,
            )
            message = response.choices[0].message if response.choices else None
            parsed = message.parsed if message else None
        except Exception as exc:  # the SDK raises its own hierarchy plus httpx errors
            raise ProviderError(f"Mistral chat failed: {exc}") from exc
        if parsed is None:
            raise ProviderError("Mistral returned no structured answer")
        return parsed

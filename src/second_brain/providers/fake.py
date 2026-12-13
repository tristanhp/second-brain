"""Deterministic fakes for tests and CI. No network, no key.

The fake embedder derives each vector from word hashes, so texts that share words get
similar vectors. That is enough for retrieval tests to be stable and meaningful, though
it knows nothing of synonyms.
"""

import hashlib
import math
import re
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel

from second_brain.providers.base import EMBEDDING_DIMENSION, ProviderError, Schema
from second_brain.schemas.answer import (
    AnswerDraft,
    CitationDraft,
    PlanDraft,
    StatementDraft,
)
from second_brain.schemas.title import TitleDraft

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


@dataclass(frozen=True)
class ChatCall:
    system: str
    user: str
    schema: type[BaseModel]


Reply = BaseModel | Exception | Callable[[ChatCall], BaseModel]

_SOURCE = re.compile(r"\[\[(S\d+):(\w+)\]\][^\n]*\n(.*?)\n\[\[/\1:\2\]\]", re.DOTALL)
_NOTE = re.compile(
    r"\[\[NOTE:(\w+)\]\]\n(?:Saved link: \S+\n\n)?(.*?)\n\[\[/NOTE:\1\]\]", re.DOTALL
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


class FakeChat:
    """Replies are scripted per call: a schema instance, an exception to raise, or a function
    of the call. When the script runs out the fake answers by itself: an analysis that
    searches for the question as typed, an answer that quotes the first sentence of the
    first source, which is the top-ranked chunk, and a title made of the note's first words.
    That keeps `/ask` and titling usable without a key."""

    model = "fake-chat"

    def __init__(self, *script: Reply) -> None:
        self.script = list(script)
        self.calls: list[ChatCall] = []

    async def structured(self, system: str, user: str, schema: type[Schema]) -> Schema:
        call = ChatCall(system, user, schema)
        self.calls.append(call)
        reply = self.script.pop(0) if self.script else self._default(call)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            reply = reply(call)
        if not isinstance(reply, schema):
            raise TypeError(f"scripted {type(reply).__name__}, but the call asked for {schema}")
        return reply

    @staticmethod
    def _default(call: ChatCall) -> BaseModel:
        if call.schema is PlanDraft:
            question = call.user.partition("Question:")[2].strip()
            return PlanDraft(search_text=question, date_from=None, date_to=None, intent="answer")
        if call.schema is AnswerDraft:
            found = _SOURCE.search(call.user)
            if found is None:
                return AnswerDraft(outcome="not_answerable", statements=[])
            first = _SENTENCE_END.split(found[3].strip(), maxsplit=1)[0]
            statement = StatementDraft(
                text=first, citations=[CitationDraft(source=found[1], quote=first)]
            )
            return AnswerDraft(outcome="answered", statements=[statement])
        if call.schema is TitleDraft:
            note = _NOTE.search(call.user)
            words = note[2].split()[:8] if note else []
            return TitleDraft(title=f"About {' '.join(words)}")
        raise TypeError(f"FakeChat has no default for {call.schema}")

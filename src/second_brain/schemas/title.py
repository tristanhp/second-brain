"""What the titling model returns."""

from pydantic import BaseModel, Field


class TitleDraft(BaseModel):
    """The whole of what a model call that titles a note may return."""

    title: str = Field(description="A specific, descriptive title of at most 80 characters")

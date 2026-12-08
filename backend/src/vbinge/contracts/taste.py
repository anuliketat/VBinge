"""Strict schemas for taste extraction (spec 8, 14.3). Unknown fields fail validation."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Quote = Annotated[str, Field(min_length=1, max_length=300)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StatedFact(_Strict):
    """Something the user actually said. `user_quote` must appear in their own text."""

    statement: Annotated[str, Field(min_length=1, max_length=300)]
    user_quote: Quote


class Hypothesis(_Strict):
    """The model's inference, not something the user said. Never applied without confirmation."""

    statement: Annotated[str, Field(min_length=1, max_length=300)]
    user_quote: Quote
    confidence: Score


class FeatureProposal(_Strict):
    feature_key: Annotated[str, Field(min_length=3, max_length=60)]
    direction: Literal["SEEK", "AVOID", "CONDITIONAL"]
    strength: Score
    confidence: Score
    explicit: bool  # true only when the user stated it directly
    user_quote: Quote


class MotifProposal(_Strict):
    label: Annotated[str, Field(min_length=1, max_length=80)]
    description: Annotated[str, Field(max_length=300)] = ""
    importance: Score
    features: Annotated[list[FeatureProposal], Field(max_length=8)]
    user_quote: Quote


class TasteExtraction(_Strict):
    user_stated: Annotated[list[StatedFact], Field(max_length=10)]
    hypotheses: Annotated[list[Hypothesis], Field(max_length=10)]
    motifs: Annotated[list[MotifProposal], Field(max_length=5)]
    # Concepts the ontology has no key for. Only ever proposals; never written into a profile.
    proposed_concepts: Annotated[list[Annotated[str, Field(max_length=60)]], Field(max_length=10)] = []


class QuestionText(_Strict):
    question: Annotated[str, Field(min_length=5, max_length=300)]

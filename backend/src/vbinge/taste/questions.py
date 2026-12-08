"""Deterministic question selection (spec 8.5). The LLM only phrases the chosen question."""

from __future__ import annotations

from dataclasses import dataclass

ASK_THRESHOLD = 0.1


@dataclass(frozen=True)
class Candidate:
    key: str
    description: str
    uncertainty: float  # 0..1, how unsure we are about this attribute
    impact: float  # 0..1, how much the answer would change recommendations
    cost: float  # 0..1, effort for the user


def question_value(c: Candidate) -> float:
    """question_value = uncertainty_reduction x recommendation_impact - interaction_cost."""
    return c.uncertainty * c.impact - c.cost


def select_question(cands: list[Candidate], threshold: float = ASK_THRESHOLD) -> Candidate | None:
    """Best candidate above the threshold, ties broken by key so the choice is reproducible."""
    ranked = sorted(cands, key=lambda c: (-question_value(c), c.key))
    return ranked[0] if ranked and question_value(ranked[0]) > threshold else None

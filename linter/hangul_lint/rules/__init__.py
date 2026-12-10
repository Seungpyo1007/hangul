"""규칙 모음. 각 규칙은 check(doc, ctx) -> list[Finding]."""

from __future__ import annotations

from . import glossary, modality, orthography, particle, style, translationese, vague

RULES = (
    ("R1", orthography.check),
    ("R2", particle.check),
    ("R3", modality.check),
    ("R4", style.check),
    ("R5", glossary.check),
    ("R6", translationese.check),
    ("R7", vague.check),
)

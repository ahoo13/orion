"""OCR interface (M3). Only the contract is defined in M0; no recogniser ships yet."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class RecognisedOdds:
    match: str
    market: str            # e.g. "1X2", "AH", "OU", "ML"
    selection: str         # e.g. "H", "home", "over"
    line: str | None       # handicap / total line as text, e.g. "-0.25"
    odds: str              # raw text, converted to Decimal by the caller
    odds_format: str       # "decimal" | "hk"
    confidence: float      # 0..1, recogniser confidence (not money -> float ok)
    source_region: tuple[int, int, int, int] | None = None


@dataclass
class OcrResult:
    items: list[RecognisedOdds] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class OddsRecogniser(Protocol):
    def recognise(self, image_bytes: bytes, hint: str | None = None) -> OcrResult:
        """Extract odds from a screenshot. Results MUST be confirmed by the user
        before any calculation; OCR output is never treated as authoritative."""
        ...

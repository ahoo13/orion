"""Turn OCR text lines from JC / Crown screenshots into CANDIDATE values.

Nothing here is authoritative: every candidate must be checked and assigned by the user
before it can be used in a calculation (the API rejects unconfirmed OCR values).

Candidate kinds:
  odds      a price such as 0.95 (HK-looking) or 1.80 (decimal-looking)
  handicap  an Asian handicap line; only half-ball lines (x.5) are supported as binary
            hedges - whole and quarter lines are returned with supported=False
  total     an over/under line (not used by the binary 2-leg hedge -> supported=False)
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Optional

# Chinese handicap names -> absolute line
CN_LINES = [
    ("两球半", "2.5"), ("两/两球半", "2.25"), ("两球/两球半", "2.25"), ("球半/两", "1.75"), ("球半/两球", "1.75"),
    ("两球", "2"), ("一球/球半", "1.25"), ("一/球半", "1.25"), ("球半", "1.5"), ("半/一", "0.75"), ("半一", "0.75"),
    ("一球", "1"), ("平/半", "0.25"), ("平半", "0.25"), ("半球", "0.5"), ("平手", "0"),
]
CN_PATTERN = "|".join(re.escape(k) for k, _ in sorted(CN_LINES, key=lambda kv: -len(kv[0])))
CN_MAP = dict(CN_LINES)
OUTCOME_LABELS = {"胜": "home win", "平": "draw", "负": "away win", "主": "home", "客": "away"}

TOKEN = re.compile(
    rf"(?P<cn>(?P<recv>受)?(?:{CN_PATTERN}))"
    r"|(?P<slash>[+-]?\d+(?:\.5)?/\d+(?:\.5)?)"
    r"|(?P<ou>[大小])\s*(?P<ouline>\d+(?:\.(?:25|5|75))?)"
    r"|(?P<signed>[+-]\d+(?:\.(?:25|5|75|0))?)(?!\d)"
    r"|(?P<odds>\d{1,2}\.\d{2,3})"
)


@dataclass
class OcrLine:
    text: str
    box: tuple[float, float, float, float]  # x0, y0, x1, y1
    score: float


@dataclass
class Candidate:
    id: int
    kind: str                 # odds | handicap | total
    value: str                # odds value, or signed/unsigned line
    raw: str                  # the exact OCR text fragment
    context: str              # whole OCR row, to locate it on the screenshot
    format_guess: Optional[str] = None   # odds: "hk" | "decimal" | None (ambiguous)
    label: Optional[str] = None          # e.g. "home win" for JC 胜
    supported: bool = True
    reason: str = ""
    sign_known: bool = True
    confidence: float = 0.0
    box: tuple[float, float, float, float] = field(default=(0, 0, 0, 0))

    def to_dict(self):
        return asdict(self)


def _line_support(line: Decimal) -> tuple[bool, str]:
    if (abs(line) * 2) % 2 == 1:
        return True, ""
    if (abs(line) * 4) % 2 == 1:
        return False, "quarter line (settles by halves) - not supported in this release"
    return False, "whole line (can push) - not supported in this release"


def rows(lines: list[OcrLine], tol: float = 0.6) -> list[list[OcrLine]]:
    """Group OCR boxes into visual rows (by vertical centre)."""
    out: list[list[OcrLine]] = []
    for ln in sorted(lines, key=lambda l: ((l.box[1] + l.box[3]) / 2, l.box[0])):
        cy = (ln.box[1] + ln.box[3]) / 2
        h = max(1.0, ln.box[3] - ln.box[1])
        if out:
            last = out[-1]
            lcy = sum((l.box[1] + l.box[3]) / 2 for l in last) / len(last)
            if abs(cy - lcy) <= tol * h:
                last.append(ln)
                continue
        out.append([ln])
    return [sorted(r, key=lambda l: l.box[0]) for r in out]


def extract(lines: list[OcrLine]) -> list[Candidate]:
    cands: list[Candidate] = []
    for row in rows(lines):
        context = " ".join(l.text for l in row)
        for ln in row:
            text = ln.text.replace(" ", "")
            for m in TOKEN.finditer(text):
                prefix = text[max(0, m.start() - 1):m.start()]
                c = None
                if m.group("cn"):
                    name = m.group("cn").removeprefix("受")
                    absval = Decimal(CN_MAP[name])
                    recv = bool(m.group("recv"))
                    value = ("+" if recv else "") + str(absval) if absval else "0"
                    ok, why = _line_support(absval)
                    c = Candidate(0, "handicap", value, m.group(0), context, supported=ok,
                                  reason=why or ("" if recv else "sign not shown: confirm giving (-) or receiving (+)"),
                                  sign_known=recv or absval == 0)
                elif m.group("slash"):
                    a, b = m.group("slash").lstrip("+-").split("/")
                    absval = (Decimal(a) + Decimal(b)) / 2
                    sign = m.group("slash")[0] if m.group("slash")[0] in "+-" else ""
                    ok, why = _line_support(absval)
                    c = Candidate(0, "handicap", f"{sign}{absval}", m.group(0), context, supported=ok, reason=why,
                                  sign_known=bool(sign) or absval == 0)
                elif m.group("ou"):
                    c = Candidate(0, "total", ("over " if m.group("ou") == "大" else "under ") + m.group("ouline"),
                                  m.group(0), context, supported=False,
                                  reason="over/under line - not used by the 2-leg binary hedge")
                elif m.group("signed"):
                    line = Decimal(m.group("signed"))
                    ok, why = _line_support(line)
                    c = Candidate(0, "handicap", m.group("signed"), m.group(0), context, supported=ok, reason=why)
                elif m.group("odds"):
                    v = Decimal(m.group("odds"))
                    if v <= 0 or v > 50:
                        continue
                    fmt = "hk" if v < 1 else None  # 1.xx can be HK (>1.00) or decimal: user decides
                    if v >= Decimal("2.0"):
                        fmt = "decimal"
                    c = Candidate(0, "odds", str(v), m.group(0), context, format_guess=fmt,
                                  label=OUTCOME_LABELS.get(prefix))
                if c is not None:
                    c.confidence = round(ln.score, 3)
                    c.box = ln.box
                    cands.append(c)
    for i, c in enumerate(cands, 1):
        c.id = i
    return cands

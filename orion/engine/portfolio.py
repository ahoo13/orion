"""Scenario space, bets, and full outcome-by-outcome P&L evaluation.

Everything in ORION reduces to: a finite list of mutually exclusive, exhaustive
scenarios; a list of bets, each knowing its gross return per unit stake and its
settlement (for rebate purposes) in every scenario. Net profit of a scenario is

    net = sum(payouts) - sum(stakes placed) + sum(rebates)

where a bet with ``placed_in`` set only costs money (and earns rebate) in the
scenarios where it was actually placed (used by staged hedging).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from itertools import product
from typing import Iterable, Mapping, Optional, Sequence

from .config import BookConfig
from .money import ENGINE_PREC, ZERO, D, Number, money
from .settlement import PUSH, Settlement

SEP = "|"


@dataclass(frozen=True)
class ScenarioSpace:
    """Cartesian product of per-match outcome labels."""

    matches: tuple[tuple[str, ...], ...]

    @staticmethod
    def of(*matches: Sequence[str]) -> "ScenarioSpace":
        return ScenarioSpace(tuple(tuple(m) for m in matches))

    def labels(self) -> list[str]:
        return [SEP.join(p) for p in product(*self.matches)]

    @staticmethod
    def parts(label: str) -> tuple[str, ...]:
        return tuple(label.split(SEP))


@dataclass(frozen=True)
class Outcome:
    returned_per_unit: Decimal  # gross amount paid back per 1 unit staked
    settlement: Settlement      # used for rebate eligibility


@dataclass
class Bet:
    name: str
    book: str
    odds: Decimal                       # display odds (decimal); product for accumulators
    outcomes: dict[str, Outcome]
    stake: Optional[Decimal] = None     # None => decision variable for the optimizer
    placed_in: Optional[frozenset[str]] = None  # None => placed in every scenario
    min_stake: Decimal = ZERO
    max_stake: Optional[Decimal] = None
    kind: str = "single"

    def is_placed(self, scenario: str) -> bool:
        return self.placed_in is None or scenario in self.placed_in

    def net_per_unit(self, scenario: str, book: BookConfig) -> Decimal:
        """Net profit per 1 unit stake in ``scenario`` (incl. rebate)."""
        if not self.is_placed(scenario):
            return ZERO
        o = self.outcomes[scenario]
        reb = book.rebate.rate * book.rebate.qualifying_fraction(o.settlement)
        return o.returned_per_unit - 1 + reb


# --------------------------------------------------------------------------- report

@dataclass
class BetLine:
    name: str
    book: str
    kind: str
    odds: Decimal
    stake: Decimal
    winning_payout: Decimal  # gross payout if the bet fully wins (stake * odds)
    conditional: bool


@dataclass
class BookSummary:
    book: str
    gross_stake: Decimal
    nominal_rebate: Decimal       # rate * gross stake (max possible)
    upfront_rebate: Decimal       # credited at placement (display only)
    actual_cash_cost: Decimal     # gross_stake - upfront_rebate (display only)
    winning_payout: Decimal       # sum of stake*odds across this book's bets
    rebate_by_scenario: dict[str, Decimal]
    payout_by_scenario: dict[str, Decimal]


@dataclass
class ScenarioResult:
    scenario: str
    stakes: Decimal
    payouts: Decimal
    rebates: Decimal
    net: Decimal


@dataclass
class Report:
    bets: list[BetLine]
    books: dict[str, BookSummary]
    scenarios: list[ScenarioResult]
    total_invested: Decimal
    max_profit: Decimal
    min_profit: Decimal
    worst_case_loss: Decimal
    roi_min: Decimal
    roi_max: Decimal
    no_loss: bool
    label: str
    warnings: list[str] = field(default_factory=list)

    def net(self, scenario: str) -> Decimal:
        for r in self.scenarios:
            if r.scenario == scenario:
                return r.net
        raise KeyError(scenario)

    def to_text(self) -> str:
        lines = []
        lines.append("BETS")
        for b in self.bets:
            cond = " (conditional)" if b.conditional else ""
            lines.append(
                f"  {b.book:<6} {b.name:<28} odds {b.odds:<8} stake {money(b.stake):>10}"
                f"  win-payout {money(b.winning_payout):>10}{cond}"
            )
        lines.append("BOOKS")
        for s in self.books.values():
            lines.append(
                f"  {s.book:<6} gross {money(s.gross_stake):>10}  rebate(nominal) {money(s.nominal_rebate):>9}"
                f"  cash cost {money(s.actual_cash_cost):>10}  win-payout {money(s.winning_payout):>10}"
            )
        lines.append("OUTCOMES")
        for r in self.scenarios:
            lines.append(
                f"  {r.scenario:<14} stakes {money(r.stakes):>10} payouts {money(r.payouts):>10}"
                f" rebates {money(r.rebates):>8}  NET {money(r.net):>10}"
            )
        lines.append(
            f"TOTAL INVESTED {money(self.total_invested)}  MAX {money(self.max_profit)}"
            f"  MIN {money(self.min_profit)}  WORST LOSS {money(self.worst_case_loss)}"
            f"  ROI(min) {(self.roi_min * 100).quantize(D('0.01'))}%"
        )
        lines.append(f"LABEL: {self.label}")
        for w in self.warnings:
            lines.append(f"WARNING: {w}")
        return "\n".join(lines)


def evaluate(*args, **kwargs) -> "Report":
    """Evaluate a fully-staked portfolio across every scenario (at ENGINE_PREC)."""
    with localcontext() as ctx:
        ctx.prec = ENGINE_PREC
        return _evaluate(*args, **kwargs)


def _evaluate(
    bets: Sequence[Bet],
    scenarios: Sequence[str],
    books: Mapping[str, BookConfig],
    stakes: Optional[Mapping[str, Number]] = None,
) -> Report:
    """Evaluate a fully-staked portfolio across every scenario."""
    stakes = stakes or {}
    resolved: list[tuple[Bet, Decimal]] = []
    for b in bets:
        s = D(stakes[b.name]) if b.name in stakes else b.stake
        if s is None:
            raise ValueError(f"bet {b.name!r} has no stake")
        if s < 0:
            raise ValueError(f"bet {b.name!r} has negative stake")
        missing = set(scenarios) - set(b.outcomes)
        if missing:
            raise ValueError(f"bet {b.name!r} missing outcomes for {sorted(missing)}")
        resolved.append((b, s))

    bet_lines = [
        BetLine(b.name, b.book, b.kind, b.odds, s, s * b.odds, b.placed_in is not None)
        for b, s in resolved
    ]

    book_names = list(dict.fromkeys(b.book for b, _ in resolved))
    summaries: dict[str, BookSummary] = {}
    for name in book_names:
        cfg = books[name]
        mine = [(b, s) for b, s in resolved if b.book == name]
        gross = sum((s for _, s in mine), ZERO)
        upfront = sum((cfg.rebate.upfront_amount(s) for _, s in mine), ZERO)
        reb_by: dict[str, Decimal] = {}
        pay_by: dict[str, Decimal] = {}
        for sc in scenarios:
            r = p = ZERO
            for b, s in mine:
                if not b.is_placed(sc):
                    continue
                o = b.outcomes[sc]
                r += cfg.rebate.rebate(s, o.settlement)
                p += s * o.returned_per_unit
            reb_by[sc] = r
            pay_by[sc] = p
        summaries[name] = BookSummary(
            book=name,
            gross_stake=gross,
            nominal_rebate=gross * cfg.rebate.rate,
            upfront_rebate=upfront,
            actual_cash_cost=gross - upfront,
            winning_payout=sum((s * b.odds for b, s in mine), ZERO),
            rebate_by_scenario=reb_by,
            payout_by_scenario=pay_by,
        )

    results: list[ScenarioResult] = []
    for sc in scenarios:
        st = sum((s for b, s in resolved if b.is_placed(sc)), ZERO)
        pay = sum((summaries[n].payout_by_scenario[sc] for n in book_names), ZERO)
        reb = sum((summaries[n].rebate_by_scenario[sc] for n in book_names), ZERO)
        results.append(ScenarioResult(sc, st, pay, reb, pay - st + reb))

    total = sum((s for _, s in resolved), ZERO)
    nets = [r.net for r in results]
    mx, mn = max(nets), min(nets)
    no_loss = mn >= 0
    if no_loss and mn > 0:
        label = "NO LOSS IN ANY MODELLED OUTCOME (subject to stated assumptions)"
    elif no_loss:
        label = "BREAK-EVEN OR BETTER IN ALL MODELLED OUTCOMES (subject to stated assumptions)"
    else:
        label = f"LOSS POSSIBLE - worst case {money(-mn)}"

    warnings = []
    for name in book_names:
        pol = books[name].rebate
        if not pol.confirmed and pol.rate > 0:
            warnings.append(pol.note or f"{name} rebate conditions are unconfirmed.")
    if any(b.placed_in is not None for b, _ in resolved):
        warnings.append(
            "Plan contains conditional (staged) bets priced at PROJECTED odds; "
            "actual results depend on odds available when they are placed."
        )

    return Report(
        bets=bet_lines,
        books=summaries,
        scenarios=results,
        total_invested=total,
        max_profit=mx,
        min_profit=mn,
        worst_case_loss=max(ZERO, -mn),
        roi_min=(mn / total) if total else ZERO,
        roi_max=(mx / total) if total else ZERO,
        no_loss=no_loss,
        label=label,
        warnings=warnings,
    )


def push_everywhere(scenarios: Iterable[str]) -> dict[str, Outcome]:
    return {s: Outcome(D(1), PUSH) for s in scenarios}

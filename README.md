# ORION — Arbitrage & Hedging Analysis System

ORION is an independent analysis tool for sports arbitrage and hedging calculations
(JC accumulators hedged at Crown, Asian handicap, staged hedging, budget optimisation).
It **does not** place bets, connect to bookmaker accounts, or fetch live odds. All odds
are entered manually (or, from M3, read from screenshots and confirmed by the user).

Status: **M0 + M1 (quantitative engine)** — v0.1.0. No web UI yet (M2).

## Quick start (V1.0 local app) — 中文说明见 [QUICKSTART.zh-CN.md](QUICKSTART.zh-CN.md)

Install once (no admin rights; copies to `%LOCALAPPDATA%\ORION\app`, adds Desktop/Start-menu shortcuts):
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithOcr
```
Then double-click **ORION** (this PC only, http://127.0.0.1:8000) or **ORION (phone access)**
(prints a phone link with a one-time access key). Data lives in `%LOCALAPPDATA%\ORION`.
From a checkout without installing: `.\ORION.cmd` / `.\ORION-LAN.cmd`.
`?example=1` loads test odds and calculates immediately.

Tests (engine + API + end-to-end):
```powershell
python -m unittest discover -s tests -t . -v
```

## Layout

| Path | Contents |
|---|---|
| `orion/engine/` | UI-independent Decimal calculation engine |
| `orion/ocr/` | OCR interface contract (M3; no recogniser yet) |
| `tests/` | Automated tests (stdlib `unittest`) |
| `examples/demo.py` | End-to-end demo with test odds |
| `SPEC.md` | Product spec, defaults, decisions & open assumptions |
| `ARCHITECTURE.md` | Components and interfaces |
| `MATHEMATICS.md` | Every formula the engine implements |
| `TESTING.md` | Test strategy and latest results |
| `ROADMAP.md` | Milestones M0–M4 |
| `CONTRIBUTING.md` | Branch and PR policy for all agents |
| `CHANGELOG.md` | Release notes |

## Team

- Product Owner: the user — final approval authority.
- Chief Architect / Quant Lead: ChatGPT — architecture, maths specs, acceptance.
- Lead Engineer: Claude Code — implementation, integration, tests.
- Independent Reviewer: Codex — code review and maths verification.

## Safety rules (binding)

No real-money betting, no bookmaker account operations, no paid odds APIs, no fabricated
odds. A result is never labelled risk-free if any modelled outcome loses money, and
"no loss" labels always carry the stated assumptions (rebate terms, settlement rules,
odds acceptance).

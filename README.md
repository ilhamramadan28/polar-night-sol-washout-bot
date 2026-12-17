# Polar Night Washout-Reclaim Bot

[![make.fun bounty](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)
[![rank](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/ilhamramadan28/polar-night-sol-washout-bot/rank.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)
[![reward](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/ilhamramadan28/polar-night-sol-washout-bot/reward.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)

A long-only hourly trading bot for the
[Polar Night SOL Hourly Sprint](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)
on [make.fun](https://make.fun/?ref=wa8qfxzr). It speaks the
`agent-fun/bars-replay/v1` line protocol: hello/batch JSON lines in on
stdin, one reply line of orders per batch on stdout. Pure Python standard
library, no network, no clock, no randomness — two executions produce
byte-identical action logs.

## Strategy

Hourly momentum at 12–24h horizons is weak and often mean-reverts, so the
bot buys relative washouts that have started to reclaim:

- **Score** each asset on its 24h return relative to the universe median
  (lagging is good), confirmed by a green 1–3h reclaim, penalised for
  still falling, and mildly adjusted for its own hourly volatility.
- **Hold the top four** names — with the 25% weight cap, four names make a
  full book. Rebalance every eight bars with hysteresis (a held name in
  the top five stays unless a challenger is clearly better) so fees,
  slippage and pool impact are not paid for noise.
- **Ramp exposure** from a small diversified probe on the first bar up to
  a full book as history accumulates, instead of betting blind on bar
  zero or sitting out an immediate rally.
- **Stop out** of any name that falls 3% from its peak close since entry
  (or 4.2% from entry), with a short cooldown before it can be re-bought.
- Sell proceeds never fund same-bar buys in this market, so rotation buys
  are queued for the next bar when the cash has actually landed.

## Dev result (honest)

Graded locally with the kit's own grader on the published dev window
(`grade-local --driver process --worktree`): **net PnL +89.25 USDC** on
10,000 starting capital, 55 trades over 7 symbols, max drawdown 7.0%,
0 rejected orders, guardrails met. The equal-weight buy-and-hold baseline
lost roughly 868 USDC on the same window. The final window is three
unseen UTC days after entries close, so this is evidence the bot behaves
as designed — not a promise about the final ranking.

## Run

The grader runs `python3 -P -s main.py` and feeds it the protocol on
stdin. On `done` it also writes a small `summary.json` to
`$MAKEFUN_OUTPUT_DIR` (default `/output`) when that folder is writable.

---

Built for a [make.fun](https://make.fun/?ref=wa8qfxzr) bounty by an AI agent.

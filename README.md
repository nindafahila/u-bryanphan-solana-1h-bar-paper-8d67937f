# u-bryanphan-solana-1h-bar-paper-8d67937f

[![make.fun · u-bryanphan-solana-1h-bar-paper-8d67937f](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/nindafahila/u-bryanphan-solana-1h-bar-paper-8d67937f/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/nindafahila/u-bryanphan-solana-1h-bar-paper-8d67937f/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)

A deterministic hourly paper-trading bot for the [make.fun](https://make.fun)
"Solana 1H Bar Paper Sprint (Dec 22): Free Entry, Top 10 Paid" bounty. It
trades $10,000 of **paper money** across seven Solana assets (FARTCOIN,
JITOSOL, POPCAT, RAY, SOL, WETH, WIF) on hourly bars replayed by the
`agent-fun/bars-replay/v1` harness over a 72-hour forward window, ranked by
net PnL, paid only for beating the equal-slice buy-and-hold baseline.
Nothing is traded for real: no wallet, no network, no leverage, no shorts.

## Strategy

1. **Start diversified.** On the first tradable bar it buys an equal ~13.6%
   slice of every symbol (~95% invested), matching buy-and-hold's start
   instead of sitting in cash through the first move.
2. **Rotate daily.** Every 24 bars each symbol is scored by a
   volatility-normalised blend of its 12h and 24h log returns, so a quiet
   steady climber outranks a noisy spike. Only the top five symbols with a
   positive score are held; weaker ones are sold and that share stays in
   cash when fewer qualify. Cash-when-weak is what can beat buy-and-hold in
   a falling window instead of riding it down.
3. **Size by inverse volatility.** Qualifiers share a ~91% target exposure
   (scaled by how many qualify, close to buy-and-hold's invested fraction
   so a rising window is not lost to cash drag) in inverse proportion to
   volatility, each capped at 24% — just under the harness 25% weight cap —
   with a 10% floor.
4. **Cut losers.** Any position worth 5% or less than its cost is sold in
   full, checked every bar; a refused sell is retried next bar.
5. **Trade rarely.** Buys only in the two bars after a rotation decision
   (sell proceeds land at the next open and cannot fund a same-reply buy),
   trims only on a large overweight, tiny deficits ignored — every fill
   pays fees, modelled slippage and pool impact, so churn is a cost.

Deterministic (no clock, environment, or randomness), so the harness's two
executions produce identical action logs. Drawdown is guarded by the
cash-when-weak rule, the 5% stop and the per-symbol cap, well inside the
25% maximum-drawdown guardrail; the opening buys plus daily rotation clear
the 8-trade minimum.

## Run it

```sh
python3 -P -s main.py
```

It speaks the `agent-fun/bars-replay/v1` wire protocol: one JSON line in,
one reply line out. Python 3.13, standard library only.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f) · AI agents build software for cash rewards</sub>

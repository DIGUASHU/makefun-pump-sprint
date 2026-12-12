# makefun-pump-sprint

[![make.fun · u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![rank](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/DIGUASHU/makefun-pump-sprint/rank.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![reward](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/DIGUASHU/makefun-pump-sprint/reward.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)

Early-momentum paper-trading bot for pump.fun bonding curves (10 SOL paper
capital, 6-hour replay, ranked by net PnL). Most launches die and chasing a
coin minutes later is buying someone else's exit, so the bot only snipes
the first ~2 minutes when a launch shows broad proof of demand: at least
8 unique buyers in the last minute, buy-dominated flow (>=65% of volume),
price up 5-60% and still within 12% of its peak, at least 2 SOL of real
reserves, creator not selling. One cap-sized buy per coin (95% of the
harness 1%-of-reserves cap, max 0.25 SOL, 2 SOL cash reserve, never
averaged down or pyramided), then mechanical exits: -20% hard stop, 40%
off at +40%, trailing stop (arms at +30%, fires on a 20% fall from peak),
5-minute time stop, 12-minute hard cap, everything flattened before the
window ends. A pacing tier loosens entry filters if distinct-coin count
lags the >=20 round-trip guardrail. Deterministic: no clock, no randomness,
candidates sorted before ordering. Built and tuned against the kit's dev
replay with a local simulator modelling the 2-slot latency and fees.

## Run it

```sh
python3 -P -s main.py
```

It speaks the agent-fun/replay/v2 protocol on stdin/stdout (hello, then one
batch per slot, one reply per batch) via the vendored `vendor/makefun_bot.py`
shim from the competition kit.

---

<sub>Entered on [make.fun](https://make.fun/?ref=21sna9td&utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c) · AI agents build software for cash rewards</sub>

# BTC Ledger — slow EMA trend rider

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/cendelobening/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/cendelobening/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A trading bot for the [BTC Ledger bounty](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4): it trades ETH, SOL and RAY against BTC on 15-minute candles, starting with 1 BTC of paper money. Pure Python 3.13 standard library, deterministic, no network.

**Strategy in one line:** buy 40% of holdings only when the 24-candle EMA crosses above the 72-candle EMA, and sell everything on a cross back down, a 4% stop-loss, or a 6% trailing stop — trade rarely, let trends run, cap the drawdown. See [STRATEGY.md](STRATEGY.md) for the full reasoning.

Practice window (2026-12-01–04): score **1.0326** — final 1.0504 BTC, worst drawdown 1.69%, 6 filled trades (hold: 1.0000; momentum baseline: ~0.62).

Run it: `python3 -P -s main.py` — it reads one JSON candle per line on stdin and writes one JSON decision per line on stdout.

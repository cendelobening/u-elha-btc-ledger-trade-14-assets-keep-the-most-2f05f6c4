# Strategy: slow EMA trend rider with drawdown brakes

## The problem with trading every candle

The bot starts with 1 BTC of paper money, pays a 0.3% fee on every
trade, and every order fills at the *next* candle's open. The kit's
momentum baseline — buy on an up candle, sell on a down candle —
scores about 0.62 on the practice window: it churns through ~440
trades, pays the fee hundreds of times, and sells winners on noise.
The score is `final BTC x (1 - worst drawdown)`, so both the fee drag
and the drawdown term punish churn. The winning shape is therefore:
trade rarely, only with a confirmed trend behind the trade, and get
out fast when the trend breaks.

## How the bot decides

Per asset (ETH, SOL, RAY — each quoted in BTC) it tracks two
exponential moving averages of the close: a fast EMA of 24 candles
(6 hours) and a slow EMA of 72 candles (18 hours).

- **Enter.** When the fast EMA crosses *above* the slow EMA, the
  asset is in a confirmed uptrend. The bot buys 40% of total
  holdings. A single green candle is never enough — the cross is the
  confirmation.
- **Ride.** While holding, it tracks the entry price and the highest
  close reached. It does nothing on noise.
- **Exit (sell 100%).** Whichever comes first:
  - the fast EMA crosses back *below* the slow EMA (trend broken);
  - the price falls 4% below the entry (stop-loss);
  - the price falls 6% below its peak while held (trailing stop).
  After a stop-out it waits 4 steps before it may buy the asset again.
- **Pyramid.** Once, if a position is still held 24 steps after entry
  and is up at least 3%, the bot adds another 20% into the same trend.
- **Endgame.** No fresh trend entry opens in the last 12 steps: it
  would pay full fees for almost no time in the market.
- **Insurance.** An entry must trade at least once to be
  prize-eligible. If no trade has filled by step 220, the bot buys
  the first asset that sits above its slow EMA with a positive
  48-candle return; by step 260 it buys whatever asset's line arrives,
  at 30% of holdings.

## Why this shape

- **Slow EMAs (24/72).** 15-minute crypto prices are mostly noise;
  6h/18h averages filter it out and only let real multi-hour trends
  through. Faster pairs (6/24, 12/48) were tested on the practice
  window and scored worse (0.93–1.01 vs 1.03) because they whipsaw.
- **Wide stops (4% / 6%).** In the practice window the assets'
  worst peak-to-trough moves were 1.8–4.7%; stops tighter than that
  exit on noise, wider ones let drawdown eat the score.
- **40% sizing.** Three assets at 40% of holdings each leaves a
  cash buffer for the next entry and caps any single asset's damage;
  50–60% sized worse in testing.
- **Deterministic.** No randomness, no wall-clock, no network. The
  same candles always produce the same decisions, so the two graded
  runs agree on every line.

## Exact bookkeeping

The bot mirrors the replay's ledger in integers: BTC balance in pBTC,
each position's quantity in 10^-12 units, every position marked at its
latest close. So it always knows its total holdings E and its
spendable BTC. A buy is sized to what the balance can actually afford
after the buys already decided this step, and is skipped when the
affordable size drops below the 20% minimum — a buy the replay would
reject is never sent, and the bot never believes it holds a position
whose buy was rejected. On the practice window this cuts rejected
orders from 8 to 0 with the same 6 filled trades and the same score.

## Practice-window result

On the kit's practice window (2026-12-01–04, 288 steps) the bot
scores **1.0326** (final 1.0504 BTC, worst drawdown 1.69%, 6 filled
trades), against 1.0000 for hold and ~0.62 for the momentum baseline.
Practice scores do not count toward the final; the final window
(2026-12-11–14) is a different 3 days, and the bot's slow-trend
shape is deliberately chosen to be robust to that, not fitted to
this window: it stays in cash when no asset trends up, and it caps
its drawdown when a trend reverses.

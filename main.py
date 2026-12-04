# BTC Ledger trend rider — pure Python 3.13 standard library, deterministic.
#
# Idea: altcoins quoted in BTC mostly drift with the market, and every
# trade costs 0.3% plus a fill at the next candle's open, so churning
# destroys the score (the kit's momentum baseline scores ~0.62 on the
# practice window). This bot therefore trades rarely and only with the
# trend behind it:
#   * Per asset it tracks a slow EMA pair (24 / 72 candles = 6h / 18h).
#   * It buys 40% of total holdings when the fast EMA crosses above the
#     slow EMA — a confirmed uptrend, not a single green candle.
#   * It sells everything when the fast EMA crosses back below the slow
#     EMA, when the price falls 4% below its entry, or when it gives back
#     6% from the peak it reached while held (trailing stop).
#   * Once, after a confirmed winner has run 24 steps and gained 3%, it
#     pyramids another 20% into the same trend.
#   * After a stop-out it waits 4 steps before it may buy again.
#   * No fresh trend entry opens in the last 12 steps: it would pay
#     full fees for almost no time in the market.
#   * Insurance: the entry must trade at least once to be prize-eligible.
#     If no trade has happened by step 220, it buys the first asset that
#     sits above its slow EMA with a positive 48-candle return; by step
#     260 it buys whatever asset's line arrives, at 30% of holdings.
#
# The score is final BTC x (1 - worst drawdown), so the wide stops and
# the cross-down exit exist to cap the drawdown term, not just to protect
# the final balance.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON line in per 15-minute
# candle (keys asset/t/open/high/low/close/volume, prices decimal integer
# strings in pBTC per whole unit), exactly one JSON decision out per
# line: {"action":"hold"} | {"action":"buy","pct":N} |
# {"action":"sell","pct":N}, N a whole number 20..100. Orders fill at
# the open of the asset's next candle, so a pending order is only
# treated as filled when the asset's next line closes exactly one step
# (15 minutes) later; otherwise it was rejected and nothing changed.
# No randomness anywhere: two runs on the same candles give identical
# decisions on every line.

import json
import sys

STEP_MS = 15 * 60_000          # one candle
FAST_N = 24                    # fast EMA length (candles)
SLOW_N = 72                    # slow EMA length (candles)
BUY_PCT = 40                   # % of total holdings on a trend entry
ADDON_PCT = 20                 # % on a confirmed pyramid add-on
ADDON_AFTER = 24               # steps after entry before an add-on
ADDON_GAIN = 0.03              # entry-to-price gain needed for an add-on
STOP_LOSS = 0.04               # sell if price falls 4% below entry
TRAIL = 0.06                   # sell if price falls 6% below its peak
COOLDOWN = 4                   # steps to wait after a stop-out
FALLBACK_STEP = 220            # step by which a first trade must happen
FALLBACK_PCT = 30              # % for the insurance first trade
LAST_STEP = 260                # step by which to buy anything, trend or not
FALLBACK_LOOKBACK = 48         # candles for the fallback trend check
NO_NEW_ENTRY_AFTER = 276       # a fresh entry this late pays full fees for
                               # almost no time in the market, so only the
                               # insurance buy (capped at LAST_STEP) may open
                               # a position after this step

HOLD = {"action": "hold"}


def ema(prev, x, n):
    """Exponential moving average; first value seeds from the price."""
    k = 2.0 / (n + 1)
    return x if prev is None else x * k + prev * (1.0 - k)


class AssetView:
    """Everything the bot remembers about one asset."""

    __slots__ = ("closes", "held", "pending", "entry", "peak",
                 "entry_step", "added", "cool", "efast", "eslow",
                 "pfast", "pslow")

    def __init__(self):
        self.closes = []        # closes seen, in order
        self.held = False       # a position is (believed) open
        self.pending = None     # (side, t) of an order waiting to fill
        self.entry = None       # fill price of the position (pBTC int)
        self.peak = None        # highest close while held (pBTC int)
        self.entry_step = None  # step number the position filled on
        self.added = False      # pyramid add-on already used
        self.cool = 0           # steps left of the post-stop cooldown
        self.efast = None       # fast EMA of closes
        self.eslow = None       # slow EMA of closes
        self.pfast = None       # fast EMA before this candle
        self.pslow = None       # slow EMA before this candle


class Bot:
    def __init__(self):
        self.views = {}
        self.step_no = 0        # 15-minute steps seen so far
        self.last_t = None      # t of the most recent step
        self.traded = False     # any buy of ours has filled yet

    def view(self, asset):
        v = self.views.get(asset)
        if v is None:
            v = AssetView()
            self.views[asset] = v
        return v

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        open_, close = c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:
            return HOLD
        o, k = int(open_), int(close)
        if o <= 0 or k <= 0:
            return HOLD

        if self.last_t != t:
            self.last_t = t
            self.step_no += 1
        v = self.view(asset)

        # An order decided on this asset's previous line filled at this
        # candle's open only when this is the very next step; otherwise
        # the replay rejected it and the position is unchanged.
        pending = v.pending
        v.pending = None
        if pending is not None and t == pending[1] + STEP_MS:
            if pending[0] == "buy":
                if not v.held:
                    v.entry = o
                    v.peak = o
                    v.entry_step = self.step_no
                    v.added = False
                v.held = True
                self.traded = True
            else:
                v.held = False
                v.entry = None
                v.peak = None
                v.entry_step = None
                v.added = False

        v.pfast, v.pslow = v.efast, v.eslow
        v.efast = ema(v.efast, k, FAST_N)
        v.eslow = ema(v.eslow, k, SLOW_N)
        v.closes.append(k)
        if v.cool > 0:
            v.cool -= 1

        if len(v.closes) < SLOW_N + 2:
            return HOLD

        if v.held:
            if k > v.peak:
                v.peak = k
            # Exits: stop-loss, trailing stop, trend breakdown.
            if (k / v.entry - 1.0 <= -STOP_LOSS
                    or k / v.peak - 1.0 <= -TRAIL
                    or v.efast < v.eslow):
                v.pending = ("sell", t)
                v.cool = COOLDOWN
                return {"action": "sell", "pct": 100}
            # Pyramid: a confirmed winner gets one add-on.
            if (not v.added and v.entry_step is not None
                    and self.step_no - v.entry_step >= ADDON_AFTER
                    and k / v.entry - 1.0 >= ADDON_GAIN):
                v.added = True
                v.pending = ("buy", t)
                return {"action": "buy", "pct": ADDON_PCT}
            return HOLD

        if v.cool > 0:
            return HOLD

        # Entry: fast EMA crosses above slow EMA. A fresh entry in the
        # last few steps pays full fees for almost no time in the market.
        if (self.step_no <= NO_NEW_ENTRY_AFTER
                and v.pfast is not None and v.pslow is not None
                and v.pfast <= v.pslow and v.efast > v.eslow):
            v.pending = ("buy", t)
            return {"action": "buy", "pct": BUY_PCT}

        # Insurance: the entry must trade at least once to be
        # prize-eligible, so late in the window take a first position.
        if not self.traded and self.step_no >= FALLBACK_STEP:
            if (len(v.closes) >= FALLBACK_LOOKBACK
                    and k > v.eslow
                    and v.closes[-1] / v.closes[-FALLBACK_LOOKBACK] - 1.0 > 0):
                v.pending = ("buy", t)
                return {"action": "buy", "pct": FALLBACK_PCT}
            if self.step_no >= LAST_STEP:
                v.pending = ("buy", t)
                return {"action": "buy", "pct": FALLBACK_PCT}
        return HOLD


def main():
    """Answer every line on stdin with one decision line on stdout,
    flushed at once, until end of input."""
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()

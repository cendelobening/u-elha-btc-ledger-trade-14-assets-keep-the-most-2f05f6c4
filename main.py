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
#   * Insurance: the entry must trade at least once to be
#     prize-eligible. If no trade has filled by step 220, it buys the
#     first asset that sits above its slow EMA with a positive
#     48-candle return; by step 260 it buys whatever asset's line
#     arrives, at 30% of holdings.
#
# The score is final BTC x (1 - worst drawdown), so the wide stops and
# the cross-down exit exist to cap the drawdown term, not just to protect
# the final balance.
#
# Exact bookkeeping: the bot mirrors the replay's ledger in integers
# (BTC balance in pBTC, each position's quantity in 10^-12 units, every
# position marked at its latest close), so it always knows its total
# holdings E and its spendable BTC. A buy is sized to what the balance
# can actually afford after the buys already decided this step, and is
# skipped when the affordable size drops below the 20% minimum — a buy
# the replay would reject is never sent, and the bot never believes it
# holds a position whose buy was rejected. Fills happen at the next
# candle's open, so a pending order is only treated as filled when the
# asset's next line closes exactly one step (15 minutes) later.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON line in per 15-minute
# candle (keys asset/t/open/high/low/close/volume, prices decimal integer
# strings in pBTC per whole unit), exactly one JSON decision out per
# line: {"action":"hold"} | {"action":"buy","pct":N} |
# {"action":"sell","pct":N}, N a whole number 20..100. No randomness
# anywhere: two runs on the same candles give identical decisions on
# every line.

import json
import sys

STEP_MS = 15 * 60_000          # one candle
PBTC = 10 ** 12                # pBTC per BTC; quantities in 10^-12 units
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
                               # almost no time in the market

HOLD = {"action": "hold"}
MIN_PCT = 20


def ema(prev, x, n):
    """Exponential moving average; first value seeds from the price."""
    k = 2.0 / (n + 1)
    return x if prev is None else x * k + prev * (1.0 - k)


def after_fee(x):
    return x * 9970 // 10000


class AssetView:
    """Everything the bot remembers about one asset."""

    __slots__ = ("closes", "qty", "pending", "entry", "peak",
                 "entry_step", "added", "cool", "efast", "eslow",
                 "pfast", "pslow")

    def __init__(self):
        self.closes = []        # closes seen, in order
        self.qty = 0            # position, in 10^-12 units of the asset
        self.pending = None     # (side, t, spend_or_qty) waiting to fill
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
        self.latest = {}        # asset -> latest close (pBTC int)
        self.btc = PBTC         # BTC balance, pBTC
        self.reserved = 0       # spend of buys decided this step, not yet filled
        self.step_no = 0        # 15-minute steps seen so far
        self.last_t = None      # t of the most recent step
        self.traded = False     # any buy of ours has filled yet

    def view(self, asset):
        v = self.views.get(asset)
        if v is None:
            v = AssetView()
            self.views[asset] = v
        return v

    def holdings(self):
        """Total holdings E: BTC balance plus every position at its
        latest close, exactly as the replay counts it."""
        e = self.btc
        for asset, v in self.views.items():
            if v.qty and asset in self.latest:
                e += v.qty * self.latest[asset] // PBTC
        return e

    def try_buy(self, asset, t, want_pct):
        """Buy want_pct of holdings if the balance can afford a legal
        trade (20% minimum); clamps the size down to what is affordable
        after the buys already decided this step. Returns the decision,
        or HOLD when nothing legal can be afforded."""
        e = self.holdings()
        afford = (self.btc - self.reserved) * 100 // e
        pct = want_pct if want_pct <= afford else afford
        if pct < MIN_PCT:
            return HOLD
        spend = e * pct // 100
        self.reserved += spend
        self.view(asset).pending = ("buy", t, spend)
        return {"action": "buy", "pct": pct}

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
            self.reserved = 0
        v = self.view(asset)
        self.latest[asset] = k

        # An order decided on this asset's previous line filled at this
        # candle's open only when this is the very next step; otherwise
        # the replay rejected it and nothing changed. Because buys are
        # only ever sent when affordable, a pending buy recorded here
        # always fills (its quantity cannot floor to zero at these
        # sizes), so the ledger below stays exact.
        pending = v.pending
        v.pending = None
        if pending is not None and t == pending[1] + STEP_MS:
            if pending[0] == "buy":
                qty = after_fee(pending[2]) * PBTC // o
                if qty > 0:
                    self.btc -= pending[2]
                    v.qty += qty
                    self.traded = True
                    if v.entry is None:
                        v.entry = o
                        v.peak = o
                        v.entry_step = self.step_no
                        v.added = False
            else:
                qty = pending[2]
                self.btc += after_fee(qty * o // PBTC)
                v.qty -= qty
                if v.qty <= 0:
                    v.qty = 0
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

        if v.qty > 0:
            if k > v.peak:
                v.peak = k
            # Exits: stop-loss, trailing stop, trend breakdown.
            if (k / v.entry - 1.0 <= -STOP_LOSS
                    or k / v.peak - 1.0 <= -TRAIL
                    or v.efast < v.eslow):
                v.pending = ("sell", t, v.qty)
                v.cool = COOLDOWN
                return {"action": "sell", "pct": 100}
            # Pyramid: a confirmed winner gets one add-on.
            if (not v.added and v.entry_step is not None
                    and self.step_no - v.entry_step >= ADDON_AFTER
                    and k / v.entry - 1.0 >= ADDON_GAIN):
                decision = self.try_buy(asset, t, ADDON_PCT)
                if decision is not HOLD:
                    v.added = True
                return decision
            return HOLD

        if v.cool > 0:
            return HOLD

        # Entry: fast EMA crosses above slow EMA. A fresh entry in the
        # last few steps pays full fees for almost no time in the market.
        if (self.step_no <= NO_NEW_ENTRY_AFTER
                and v.pfast is not None and v.pslow is not None
                and v.pfast <= v.pslow and v.efast > v.eslow):
            return self.try_buy(asset, t, BUY_PCT)

        # Insurance: the entry must trade at least once to be
        # prize-eligible, so late in the window take a first position.
        if not self.traded and self.step_no >= FALLBACK_STEP:
            if (len(v.closes) >= FALLBACK_LOOKBACK
                    and k > v.eslow
                    and v.closes[-1] / v.closes[-FALLBACK_LOOKBACK] - 1.0 > 0):
                return self.try_buy(asset, t, FALLBACK_PCT)
            if self.step_no >= LAST_STEP:
                return self.try_buy(asset, t, FALLBACK_PCT)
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

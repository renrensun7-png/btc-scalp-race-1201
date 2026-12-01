"""BTC scalp race bot (make.fun btc-race-4h-20261201-1000).

Strategy: a core long position plus a mean-reversion grid sleeve, built for
the race's own rules (agent-fun/bars-replay/v1, 1-minute cbBTC bars, orders
fill at the next bar's open, 4 bps fee + 2 bps slippage + pool impact,
$1,000 paper, long only, at least 20 trades of $100+ and max drawdown 25%
on the 4-hour race window, dev-window net PnL above $0 to qualify).

  - Core: buy 100% of cash on the first bar and hold it. One-minute bars of
    BTC are close to a random walk with tiny drift, so no 1-minute signal
    earns its round-trip cost on its own; the core simply rides the drift
    instead of churning on noise. This round's dev window rises +290 bps
    start to end (vs +104 bps last round) with 7.5 bps 1-minute stdev, so
    full exposure was re-tested and kept: a parameter sweep over core
    70/80/90/100, grid 6..20 bps and band 2..4 put core 100 / grid 20 /
    band 2 first on dev PnL (+$20.36) while every candidate cleared the
    trade bar in all 41 sliding 240-bar windows.
  - Grid sleeve: sells $100 slices on a 20 bps price grid — sell a slice
    20 bps above the last grid trade, buy it back 20 bps below — with at
    most 2 slices out in either direction, so the sleeve banks the
    back-and-forth while the core stays put. A $100 round trip costs about
    13 bps (4 fee + 2 slippage + ~1 impact each way), so the 20 bps step
    clears it with margin per leg.
  - Trade-count guard: the race window is 240 bars and the bar counts
    20 filled trades. From bar 150, if fewer than 22 trades have filled,
    the bot flips a $100 slice every 2 bars until the count reaches 22,
    so a quiet or one-way window still clears the bar. The guard only
    runs in bars 150..239, so on the 1,440-bar dev window it can fire at
    most a few times and costs almost nothing there.

All decisions are pure functions of the bars and fills seen so far: no
clock, no network, no randomness, no files. The same bars always give the
same orders. Amounts are integers in quote units (1 USDC = 1,000,000).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
# Grid step in basis points: sell a slice G bps above the level, buy one
# back G bps below it. A $100 round trip costs about 13 bps (4 fee + 2
# slippage + ~1 impact each way), so G must clear half of that per leg.
GRID_BPS = 20
# Size of one grid slice, in quote units ($100 = the minimum buy notional).
SLICE = 100_000_000
# Core position: share of starting cash bought on the first bar.
CORE_PCT = 100
# Grid band: at most this many slices out in either direction.
MAX_OUT = 2
# Trade-count guard (race window = 240 bars, bar needs 20 filled trades).
GUARD_FROM = 150
GUARD_UNTIL = 240
GUARD_GAP = 2
GUARD_TARGET = 22
# Slippage cap on every order, 1% past the close it was decided on.
MAX_SLIPPAGE_BPS = 100

closes = []
level = None
entered = False
sold = 0
bought = 0
fills_seen = 0
last_trade_bar = -100


def slice_qty(state, close):
    """Smallest qty worth at least $100 at this close (ceil, not floor: a
    floored qty is worth just under $100 and the engine rejects it)."""
    held = state.positions.get(SYMBOL)
    qty = held.qty if held is not None else 0
    q = (SLICE * 10**7 + close - 1) // close
    return min(qty, q)


def on_batch(state, batch):
    global level, entered, sold, bought, fills_seen, last_trade_bar
    for fill in batch.get("fills", []):
        if fill.get("status") == "filled" and fill.get("symbol") == SYMBOL:
            fills_seen += 1
            last_trade_bar = state.seq
    bar = None
    for b in batch.get("bars", []):
        if b.get("symbol") == SYMBOL:
            bar = b
            break
    if bar is None:
        return []
    close = int(bar["c"])
    closes.append(close)
    held = state.positions.get(SYMBOL)
    qty = held.qty if held is not None else 0

    if not entered:
        if qty == 0 and fills_seen == 0:
            # No position and nothing ever filled: (re)send the core entry.
            # The first send fills at the next bar's open; if it were ever
            # rejected, this resends it instead of leaving the bot in cash.
            level = close
            last_trade_bar = state.seq
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": state.cash * CORE_PCT // 100,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        entered = True
    if level is None:
        level = close
        return []

    order = None
    if close >= level * (10000 + GRID_BPS) // 10000 and sold < MAX_OUT and qty > 0:
        q = slice_qty(state, close)
        if q == qty or q * close // 10**7 >= SLICE:
            sold += 1
            bought = max(0, bought - 1)
            level = close
            order = {"side": "sell", "symbol": SYMBOL, "qty": q,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}
    elif close <= level * (10000 - GRID_BPS) // 10000 and bought < MAX_OUT \
            and state.cash >= SLICE:
        bought += 1
        sold = max(0, sold - 1)
        level = close
        order = {"side": "buy", "symbol": SYMBOL,
                 "notional_quote_units": min(SLICE, state.cash),
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}

    if order is None and GUARD_FROM <= state.seq < GUARD_UNTIL \
            and fills_seen < GUARD_TARGET \
            and state.seq - last_trade_bar >= GUARD_GAP:
        if state.cash >= SLICE:
            bought = min(MAX_OUT, bought + 1)
            sold = max(0, sold - 1)
            level = close
            order = {"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": SLICE,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}
        elif qty > 0:
            q = slice_qty(state, close)
            if q == qty or q * close // 10**7 >= SLICE:
                sold = min(MAX_OUT, sold + 1)
                bought = max(0, bought - 1)
                level = close
                order = {"side": "sell", "symbol": SYMBOL, "qty": q,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}

    if order is not None:
        last_trade_bar = state.seq
        return [order]
    return []


makefun_bars.run(on_batch)

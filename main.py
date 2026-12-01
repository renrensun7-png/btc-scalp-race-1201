"""BTC scalp grid bot for make.fun btc-race-4h-20261201-1000.

The idea, in one paragraph: buy the whole $1,000 cash on the first bar and
hold it. One-minute BTC is close to a random walk with a small upward drift,
so the core rides the drift instead of churning on noise, and a full-size
round trip costs about 26 bps, so trading often mostly pays fees. Around
that core, run a ladder that walks with the market: the rung is the last
grid trade's own fill price, and a rung is 20 bps. When the close climbs
20 bps above the last grid trade, sell one $100 slice; when it falls 20
bps below it, buy one slice back for $100 of cash. At most two slices sit
out in either direction. A slice sold is $100 of BTC at the latest close;
a slice bought back costs $100 of cash, so a buy-back only goes out when
the cash is actually there. Late in the window (bars
150-239) a guard flips one slice every two bars until 22 fills are on the
books, so the 20-trade bar is met even on a quiet window.

Everything here is deterministic: no clock, no network, no randomness, no
environment. The only inputs are the bars the harness sends, and the only
state is the few numbers below, so two runs on the same data answer alike.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
SLICE = 100_000_000           # $100, in quote units (USDC has 6 decimals)
GRID_BPS = 20                 # one ladder rung, in basis points
BAND = 2                      # at most this many slices sold at once
MAX_SLIPPAGE_BPS = 200        # a fill may sit this far from the last close
GUARD_FIRST = 150             # guard window, in bars of the scored window
GUARD_LAST = 239
GUARD_EVERY = 2               # flip one slice every two bars while guarding
GUARD_TRADES = 22             # stop flipping once this many fills are booked


class GridBot:
    """The whole strategy as plain numbers: nothing here reads the outside."""

    def __init__(self):
        self.core_order = None   # client id of the core buy, while unanswered
        self.core_done = False   # the core buy has filled
        self.ref = None          # last grid trade's fill price, the rung
        self.level = 0           # slices sold net (-BAND..BAND)
        self.fills = 0           # filled orders so far, flatten closes excluded
        self.seq_no = 0          # client ids handed out

    def _next_id(self):
        self.seq_no += 1
        return "g%d" % self.seq_no

    def _buy(self, notional):
        return {"side": "buy", "symbol": SYMBOL,
                "notional_quote_units": notional,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
                "client_id": self._next_id()}

    def _sell(self, qty):
        return {"side": "sell", "symbol": SYMBOL,
                "qty": qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
                "client_id": self._next_id()}

    def _slice_qty(self, state, price):
        """How much BTC $100 buys at `price`, rounded up so its value at that
        price is at least $100 (a smaller partial sell would be refused)."""
        sym = state.symbols[SYMBOL]
        quote_scale = state.hello["capital"]["quote_scale"]
        num = SLICE * 10 ** (sym["qty_scale"] + sym["price_scale"])
        den = price * 10 ** quote_scale
        qty = (num + den - 1) // den
        for _ in range(4):
            if state.value(SYMBOL, qty, price) >= SLICE:
                return qty
            qty += 1
        return qty

    def _sell_for(self, state, price):
        """One $100 slice sold at `price`, or None when there is nothing
        sellable (no position, or the slice would be smaller than $100)."""
        held = state.positions.get(SYMBOL)
        if held is None or held.qty <= 0:
            return None
        qty = self._slice_qty(state, price)
        if qty > held.qty:
            qty = held.qty
        if qty <= 0:
            return None
        if qty < held.qty and state.value(SYMBOL, qty, price) < SLICE:
            return None
        return self._sell(qty)

    def _can_buy_back(self, state):
        """A $100 buy-back is affordable and fits the weight cap."""
        if state.cash < SLICE:
            return False
        held = state.positions.get(SYMBOL)
        held_value = state.value(SYMBOL, held.qty) if held else 0
        return held_value + SLICE <= state.equity

    def _apply_fills(self, batch):
        """Fold the previous batch's fills in: count them, settle the core,
        and move the ladder level only on fills that actually landed."""
        for fill in batch.get("fills", []):
            cid = fill.get("client_id")
            if fill.get("status") == "filled":
                if str(cid).startswith("_flatten_"):
                    continue
                self.fills += 1
                price = int(fill.get("price") or 0)
                if cid == self.core_order:
                    self.core_order = None
                    self.core_done = True
                    if price > 0:
                        self.ref = price
                elif fill.get("side") == "sell":
                    self.level = min(BAND, self.level + 1)
                    if price > 0:
                        self.ref = price
                elif fill.get("side") == "buy":
                    self.level = max(-BAND, self.level - 1)
                    if price > 0:
                        self.ref = price
            elif cid == self.core_order:
                # Rejected: the core goes out again on this batch.
                self.core_order = None

    def on_batch(self, state, batch):
        self._apply_fills(batch)
        if state.warming_up:
            return []
        bar = state.seq - state.warmup_bars
        if not self.core_done and self.core_order is None and state.cash > 0:
            order = self._buy(state.cash)
            self.core_order = order["client_id"]
            return [order]
        if not self.core_done:
            return []
        if self.ref is None:
            close = state.close(SYMBOL)
            if close:
                self.ref = close
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []
        # A rung is 20 bps from the last grid trade's fill price: up a
        # rung, sell one slice; down a rung, buy one back.
        up = (close - self.ref) * 10000 >= self.ref * GRID_BPS
        down = (self.ref - close) * 10000 >= self.ref * GRID_BPS
        # Late-window guard: flip one slice every other bar until the
        # trade count is safe, so the 20-trade bar holds on any window.
        if GUARD_FIRST <= bar <= GUARD_LAST and self.fills < GUARD_TRADES and bar % GUARD_EVERY == 0:
            if self.level > 0 and self._can_buy_back(state):
                return [self._buy(SLICE)]
            if self.level < BAND:
                order = self._sell_for(state, close)
                return [order] if order else []
            return []
        if up and self.level < BAND:
            order = self._sell_for(state, close)
            return [order] if order else []
        if down and self.level > -BAND and self._can_buy_back(state):
            return [self._buy(SLICE)]
        return []


_BOT = GridBot()


def _on_batch(state, batch):
    return _BOT.on_batch(state, batch)


makefun_bars.run(_on_batch)

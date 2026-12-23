"""Clean hourly Solana paper bot: cash first, then follow strength.

The final window is 72 hourly bars (25-28 Dec UTC) with no warm-up,
ranked by net PnL, and a prize requires beating equal-weight
buy-and-hold.  Buying the whole basket at the open inherits whatever
the window does, so this bot starts almost entirely in cash: a 3.5%
probe split evenly across every symbol (about $50 a name), which
keeps a little exposure if the window rallies immediately and,
together with the rotations, comfortably clears the 8-trade
guardrail.

Every 12 bars it ranks the symbols by their 12-bar return and
rotates into the top four, but only names up more than 2% over that
span -- below that bar, hourly noise is not a trend worth paying
fees for, and the money stays in cash instead.  Selected names are
targeted at 24.5% of equity each, just under the 25% weight cap, so
a price move between decision and fill cannot push an order over
the cap.  If nothing qualifies, everything is sold back to cash.

Between rotations a 6% trailing stop guards each holding: if a
name's close falls more than 6% below the highest close seen since
it was bought, it is sold at the next bar and not rebought until a
later rotation selects it again.  In backtests this cost almost
nothing in normal windows and caps the damage of a sharp reversal
in a holiday window.

Rebalancing takes two bars because a sell's proceeds cannot fund a
buy in the same reply: one bar sells whatever is not selected (or
trims a holding above target), the next tops the selected names up
with the cash then on hand, strongest name first.  A $25 dust band
stops tiny gaps from churning fees.

Parameters were chosen on rolling 72-hour slices of the kit's dev
window scored against buy-and-hold (12-bar lookback/rotation,
top-4, 2% gate, 3.5% probe beat the baseline on 10 of 11 slices,
mean excess about +3.7%, worst slice about flat, max drawdown
about 1.5%), favouring settings that held up across slices rather
than the single best slice.  Faster rotations, lower gates,
risk-adjusted ranking, mid-rotation exits and score-weighted
sizing all did worse on the same slices.

Fully deterministic: no clock, no environment, no randomness; every
decision depends only on bar closes and the account state, so the
two graded executions produce byte-identical action logs.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
)
import makefun_bars

LOOKBACK = 12          # bars of momentum history per ranking
ROTATE_EVERY = 12      # bars between rotations
TOP_K = 4              # most names held after a rotation
MIN_RETURN_BPS = 200   # a name must be up >2% over the lookback
TARGET_BPS = 2450      # per-name target weight, under the 25% cap
PROBE_BPS = 350        # 3.5% of equity invested at the open
TRAIL_BPS = 600        # sell if close drops >6% below its peak close
DUST = 25_000_000      # $25 in micro-USDC: ignore smaller adjustments
MAX_SLIPPAGE_BPS = 1000

closes = {}            # symbol -> list of closes, oldest first
peaks = {}             # symbol -> highest close since it was bought
pending_targets = None  # symbol -> target micro-USDC, bought next bar
started = False


def record(batch):
    for bar in batch["bars"]:
        closes.setdefault(bar["symbol"], []).append(int(bar["c"]))


def buy_order(symbol, amount):
    return {
        "side": "buy",
        "symbol": symbol,
        "notional_quote_units": amount,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def sell_order(symbol, qty):
    return {
        "side": "sell",
        "symbol": symbol,
        "qty": qty,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def probe_buys(state):
    symbols = [s["symbol"] for s in state.hello["symbols"]]
    priced = [s for s in symbols if state.close(s) is not None]
    if not priced:
        return []
    budget = state.equity * PROBE_BPS // 10000
    slice_each = budget // len(priced)
    orders = []
    cash = state.cash
    for symbol in priced:
        amount = min(slice_each, state.weight_room(symbol), cash)
        if amount >= DUST:
            orders.append(buy_order(symbol, amount))
            cash -= amount
            peaks[symbol] = closes[symbol][-1]
    return orders


def trailing_stop_sells(state):
    """Sell holdings whose close fell >6% below their peak close."""
    orders = []
    for symbol, holding in sorted(state.positions.items()):
        if holding.qty <= 0 or symbol not in closes:
            continue
        last = closes[symbol][-1]
        peak = max(peaks.get(symbol, last), last)
        peaks[symbol] = peak
        if last * 10000 < peak * (10000 - TRAIL_BPS):
            orders.append(sell_order(symbol, holding.qty))
            peaks.pop(symbol, None)
    return orders


def rotation_sells(state):
    """Rank by 12-bar return; sell non-winners now, buy winners next."""
    global pending_targets
    scored = []
    for symbol, history in closes.items():
        if len(history) > LOOKBACK and history[-1 - LOOKBACK] > 0:
            ret_bps = (
                (history[-1] - history[-1 - LOOKBACK])
                * 10000
                // history[-1 - LOOKBACK]
            )
            scored.append((ret_bps, symbol))
    scored.sort(reverse=True)
    selected = [
        symbol for ret, symbol in scored[:TOP_K] if ret > MIN_RETURN_BPS
    ]
    target_each = state.equity * TARGET_BPS // 10000
    pending_targets = {symbol: target_each for symbol in selected}
    orders = []
    for symbol, holding in sorted(state.positions.items()):
        if holding.qty <= 0:
            continue
        value = state.value(symbol, holding.qty)
        keep = target_each if symbol in pending_targets else 0
        excess = value - keep
        if excess >= DUST:
            qty = holding.qty if keep == 0 else holding.qty * excess // value
            if qty > 0:
                orders.append(sell_order(symbol, qty))
        if keep == 0:
            peaks.pop(symbol, None)
    return orders


def top_up_buys(state):
    global pending_targets
    targets, pending_targets = pending_targets, None
    orders = []
    cash = state.cash
    # Targets keep rank order, so if cash runs short the strongest
    # name is filled first rather than the alphabetically first.
    for symbol in targets:
        holding = state.positions.get(symbol)
        held_value = state.value(symbol, holding.qty) if holding else 0
        gap = targets[symbol] - held_value
        amount = min(gap, state.weight_room(symbol), cash)
        if amount >= DUST:
            orders.append(buy_order(symbol, amount))
            cash -= amount
            # Keep the higher peak if the name was already held, so
            # topping up never loosens its trailing stop.
            peaks[symbol] = max(peaks.get(symbol, 0), closes[symbol][-1])
    return orders


def on_batch(state, batch):
    global started
    record(batch)
    if state.warming_up:
        return []
    rel = state.seq - state.warmup_bars
    if not started:
        started = True
        return probe_buys(state)
    if pending_targets is not None:
        return top_up_buys(state)
    if rel >= LOOKBACK and rel % ROTATE_EVERY == 0:
        return rotation_sells(state)
    return trailing_stop_sells(state)


makefun_bars.run(on_batch)

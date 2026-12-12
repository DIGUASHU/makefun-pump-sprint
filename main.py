"""Early-momentum paper-trading bot for pump.fun bonding curves.

Idea: most new pump.fun coins die, and chasing a coin minutes later is
usually buying someone else's exit. The one repeatable edge in the dev
replay is the first minute: a launch that immediately pulls real SOL
into its curve on buy-dominated flow tends to keep running briefly.
So this bot snipes only that early proof of demand -- broad buying
from many wallets, near the peak, not yet parabolic -- buys one small
cap-sized stake, and exits mechanically (wide hard stop, take-profit
ladder, trailing stop, short time stop).
One shot per coin: after an exit the coin is never rebought, which
also spreads trades across many distinct coins.

Wire protocol: agent-fun/replay/v2 via the vendored makefun_bot shim.
The harness sends a hello, then one batch per slot (events, marks, fills,
account); on_batch returns that slot's orders. Deterministic: no clock,
no randomness, candidates are sorted before any order is placed.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry filters (slots are ~0.4s; 150 slots ~ 1 minute) ---
WINDOW = 150               # lookback for momentum / flow
MIN_AGE_SLOTS = 5          # let the first trades print
MAX_AGE_SLOTS = 300        # ~2 min: the early-demand edge decays fast after this
MIN_REAL_SOL = 2.0         # real reserves; also makes the 1% size cap >= 0.02 SOL
MAX_REAL_SOL = 40.0        # already huge in 2 minutes = crowded, skip
MIN_RET = 0.05             # price up at least 5% over the window / from launch
MAX_RET = 0.60             # up more than 60% in a minute = exhausted, skip
MIN_BUY_SHARE = 0.65       # buy volume / total volume over the window
MIN_BUY_VOL_SOL = 1.0      # real money behind the move, not dust
MIN_UNIQUE_BUYERS = 8      # breadth: many wallets, not one dev bundle
MAX_MULT_FROM_CREATE = 4.0  # do not chase a coin already up 4x from launch
MAX_DRAWDOWN_FROM_PEAK = 0.12  # must still be near its peak: strength, not a dip

# --- sizing ---
MAX_STAKE_SOL = 0.25       # per coin; the harness cap (1% of real) usually binds
CASH_RESERVE_SOL = 2.0     # always keep this much of the 10 SOL unspent
BUY_SLIPPAGE_BPS = 2500    # 2-slot latency on a fast coin; a failed tx costs 2%
SELL_SLIPPAGE_BPS = 4000   # exits must fill; price protection is the stop itself

# --- exits (net of the ~1.25% sell fee) ---
STOP_LOSS = -0.20          # wide: these coins routinely dip 15% and recover
TAKE_PROFIT_1 = 0.40       # sell TP1_FRACTION here
TP1_FRACTION = 0.40
TRAIL_ARM = 0.30           # trailing stop arms once net gain reaches this
TRAIL_DRAWDOWN = 0.20      # ...and fires on this fall from the peak price
TIME_STOP_SLOTS = 750      # ~5 min without progress -> leave
TIME_STOP_MIN_GAIN = 0.10
MAX_HOLD_SLOTS = 1800      # ~12 min hard cap

# --- pacing / end of the 6h final window (~54,000 slots) ---
WINDOW_SLOTS = 54000
TARGET_COINS = 36          # pacing target: guardrail needs >= 20 round trips
NO_NEW_BUYS_AFTER = 48000
FLATTEN_AFTER = 51000      # close everything ourselves before the harness does


class Coin:
    """Per-coin history the bot builds from the event stream."""

    __slots__ = ("mint", "creator", "created_slot", "create_price", "trades",
                 "peak_price", "entry_slot",
                 "peak_since_entry", "tp1_done", "exited")

    def __init__(self, mint):
        self.mint = mint
        self.creator = None
        self.created_slot = None
        self.create_price = None
        self.trades = deque()          # (slot, price, is_buy, quote_lamports, user)
        self.peak_price = 0.0
        self.entry_slot = None
        self.peak_since_entry = 0.0
        self.tp1_done = False
        self.exited = False


coins = {}
first_slot = None
bought_mints = set()


def price_of(curve):
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def record_events(batch):
    """Fold this batch's events into per-coin history; return mints that traded."""
    traded = []
    for e in batch["events"]:
        mint = e["mint"]
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = Coin(mint)
        if e["event"] == "CreateEvent":
            coin.creator = e.get("creator")
            coin.created_slot = e["slot"]
            vt = int(e["virtual_token_reserves"])
            if vt > 0:
                coin.create_price = int(e["virtual_quote_reserves"]) / vt
        elif e["event"] == "TradeEvent":
            vt = int(e["virtual_token_reserves"])
            if vt <= 0:
                continue
            p = int(e["virtual_quote_reserves"]) / vt
            coin.trades.append((e["slot"], p, bool(e["is_buy"]),
                                int(e["quote_amount"]), e.get("user")))
            if p > coin.peak_price:
                coin.peak_price = p
            traded.append(mint)
            # keep ~50 minutes of history; older trades cannot affect a decision
            cutoff = e["slot"] - 7500
            while coin.trades and coin.trades[0][0] < cutoff:
                coin.trades.popleft()
    return traded


def window_stats(coin, slot, window):
    """(return, buy_vol, sell_vol, unique_buyers, creator_sold) over the window."""
    start = slot - window
    base_price = None
    buy_vol = sell_vol = 0
    buyers = set()
    creator_sold = False
    for t_slot, p, is_buy, quote, user in coin.trades:
        if t_slot <= start:
            base_price = p
            continue
        if is_buy:
            buy_vol += quote
            if user:
                buyers.add(user)
        else:
            sell_vol += quote
            if user and coin.creator and user == coin.creator:
                creator_sold = True
    last_price = coin.trades[-1][1] if coin.trades else 0.0
    ret = (last_price / base_price - 1.0) if base_price else None
    return ret, buy_vol, sell_vol, len(buyers), creator_sold


def pending_mints(state, side):
    return {p.order["mint"] for p in state.pending.values() if p.order["side"] == side}


def exit_orders(state, slot, elapsed):
    """Mechanical exits for every held position. Sells come before buys."""
    orders = []
    selling = pending_mints(state, "sell")
    for mint in sorted(state.positions):
        if mint in selling:
            continue
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        coin = coins.get(mint)
        if curve is None or curve.complete or holding.token_amount <= 0:
            continue
        if coin is None:
            coin = coins[mint] = Coin(mint)
        p = price_of(curve)
        if p <= 0:
            continue
        if coin.entry_slot is None:
            coin.entry_slot = slot
            coin.peak_since_entry = p
        coin.peak_since_entry = max(coin.peak_since_entry, p)
        # net gain if sold now: sell fee ~1.25% against the recorded cost
        cost_per_token = holding.cost_lamports / holding.token_amount
        net = p * 0.9875 / cost_per_token - 1.0 if cost_per_token > 0 else 0.0
        held = slot - coin.entry_slot
        sell_all = (
            elapsed >= FLATTEN_AFTER
            or net <= STOP_LOSS
            or held >= MAX_HOLD_SLOTS
            or (held >= TIME_STOP_SLOTS and net < TIME_STOP_MIN_GAIN)
            or (coin.peak_since_entry > 0 and net >= 0
                and p <= coin.peak_since_entry * (1 - TRAIL_DRAWDOWN)
                and coin.peak_since_entry * 0.9875 / cost_per_token - 1.0 >= TRAIL_ARM)
        )
        if sell_all:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            coin.exited = True
        elif net >= TAKE_PROFIT_1 and not coin.tp1_done:
            amount = int(holding.token_amount * TP1_FRACTION)
            if amount > 0:
                orders.append({"side": "sell", "mint": mint, "token_amount": amount,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
                coin.tp1_done = True
    return orders


def entry_candidates(state, slot, traded, level):
    """Score fresh momentum breakouts among coins that traded this batch.

    level is the pacing tier: 0 = full filters, 1 = behind the distinct-coin
    pace, 2 = well behind (quiet market) -- filters loosen so the >=20
    round-trip guardrail is still met, but breadth/share/near-peak stay.
    """
    min_ret = (MIN_RET, 0.0, 0.0)[level]
    min_real = (MIN_REAL_SOL, 1.5, 1.2)[level]
    min_buyers = (MIN_UNIQUE_BUYERS, 5, 4)[level]
    max_age = (MAX_AGE_SLOTS, 600, 1500)[level]
    scored = []
    for mint in sorted(set(traded)):
        coin = coins[mint]
        if coin.exited or mint in state.positions or mint in bought_mints:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if coin.created_slot is None:
            continue
        age = slot - coin.created_slot
        if age < MIN_AGE_SLOTS or age > max_age:
            continue
        real_sol = curve.real_quote_reserves / SOL
        if real_sol < min_real or real_sol > MAX_REAL_SOL:
            continue
        p = price_of(curve)
        if p <= 0 or not coin.create_price:
            continue
        if p / coin.create_price > MAX_MULT_FROM_CREATE:
            continue
        if coin.peak_price > 0 and p < coin.peak_price * (1 - MAX_DRAWDOWN_FROM_PEAK):
            continue
        ret, bv, sv, buyers, creator_sold = window_stats(coin, slot, WINDOW)
        if ret is None:
            ret = p / coin.create_price - 1.0  # coin younger than the window
        if ret < min_ret or ret > MAX_RET:
            continue
        if creator_sold or buyers < min_buyers:
            continue
        if bv < MIN_BUY_VOL_SOL * SOL:
            continue
        if bv / (bv + sv) < MIN_BUY_SHARE:
            continue
        # score: momentum first, breadth and real reserves as tie-breakers
        score = ret + 0.02 * buyers + 0.01 * min(real_sol, 20.0)
        scored.append((-score, mint))
    scored.sort()
    return [mint for _, mint in scored]


def on_batch(state, batch):
    global first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    elapsed = slot - first_slot
    traded = record_events(batch)
    caps = state.hello["caps"]
    orders = exit_orders(state, slot, elapsed)

    if elapsed < NO_NEW_BUYS_AFTER:
        # pace check: relax entry filters if distinct coins lag the guardrail
        expected = TARGET_COINS * elapsed / WINDOW_SLOTS
        level = 0 if len(bought_mints) >= expected else (
            1 if len(bought_mints) >= expected * 0.6 else 2)
        slots_free = caps["max_open_positions"] - state.committed_position_count()
        free = state.free_cash_lamports() - int(CASH_RESERVE_SOL * SOL)
        tx = state.tx_fee_lamports()
        # one buy per coin, never averaged down or pyramided: in the dev
        # replay, adds concentrated exactly the positions that then crashed
        for mint in entry_candidates(state, slot, traded, level):
            if slots_free <= 0 or len(orders) >= caps["max_orders_per_batch"]:
                break
            # 95% of the cap: reserves can dip in the 2-slot latency window,
            # and an order over the cap at execution is rejected outright
            cap = state.max_buy_lamports(mint) * 95 // 100
            amount = min(cap, int(MAX_STAKE_SOL * SOL))
            if amount < SOL // 50:  # below 0.02 SOL the fees eat the trade
                continue
            if free < amount + tx:
                continue
            orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            free -= amount + tx
            bought_mints.add(mint)
            slots_free -= 1
    return orders[: caps["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)

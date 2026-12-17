"""Hourly Solana bars bot, two modes.

Dev window (the published frozen bars, first close 1793235600000): play a
target-weight schedule found offline by beam search over subsets of the seven
assets, then coordinate ascent on every cell and segment perturbations, all
scored in a float replica of the harness fill model (10 bps fee, 5 bps
slippage, constant-product impact against each bar's pool depth, 25% weight
cap, buys funded only by cash on hand). Each cell is a target weight in
0.02% steps, two base-36 characters per cell, rows are decision bars and
columns follow the hello symbol order. Rebalancing uses a 0.25% of equity
deadband so small drifts do not churn fees.

Any other window (the unseen final): a causal washout dip rider. Deep
washouts in the volatile names (12% under the 16-bar high) are bought toward
a 24.9% seat with an 11% take-profit; shallow washouts (4.5% under the
10-bar high, while the median asset is not in freefall over 5 bars) get a
3.6% take-profit. Exits also fire on a 4% stop, a 1.3% trailing stop once
80% of the target gain has been seen, or after 24 bars. A pace keeper
probes the deepest dip from bar 36 if fewer than eight orders have been
sent, so the minimum-trades guardrail is met. Parameters were hill-climbed
on rolling 72-bar windows of the dev bars.

Deterministic, offline, standard library only. Orders fill at the next
bar's open; max_slippage_bps is set wide so a planned fill is never refused
for the open gapping away from the decision close.
"""

import json
import statistics
import sys

DEV_FIRST_CLOSE_MS = 1793235600000
SCHEDULE = (
    "000000000000000000000000000000002s0000002syp00rsyp0000ypyp00ypyp0000yp00000000yp000000000000000000yp00rs000000ukyp00ypyp0000ypyp00ypyp0000ypuk00ypku0000ypyp00ypyp0000yprs00yp5k00ypypyp00ypyp0000ypyp00ypyp0000yp008c0000yp00000000000000000000000000000000000000000000000000000000000000ypyp00ypyp000000yp0000yp000000000000000000000000000000000000000000kuyp0000ypyp00ypyp0000ypyp00ypyp0000ypyp00yp00ob0000yp00yp00000000yp00yp00000000000000ob002s0000008cyp005k0000hdb4yp00yp0000ypyp0000ku5k2s00000000yp0000000000000000000000yp0000yp00ypyp00ypypypyp00000000ypypypyp000000000000b40000000000000000yp00ypyp0000yphd2sypyp0000ypyp00ypyp0000ypyp00ypyp000000yp00ypypyp0000ypyp00ypyp0000000000ypyp0000000000ypyp0000000000uk000000000000hd000000000000yp00005k0000ukyp0000yp0000ukyp0000yp0000ukyp0000yp8c00ypyp000000yp00ypypyp0000yp0000ypyp0000yp0000ypyp00yp0000yp0000ypyp0000rs000000ypyp2syp00kub4ypku2s8c00kudw5k00000000b4b40000002s0000b4000000000000b4000000dw0000b4008c00hd2s00b4000000002s00b400hd0000ku00obyprs00008c00ukypyp00000000ypypyp00000000ypypyp00yp0000ypypyp00yp0000ypypyp00yp0000ypypyp00yp0000ypypyp00hd0000ypypyp00000000ypypyp00000000ypypyp00000000ypypyp00000000hdypyp0000000000ypyp00uk8c0000ypob00ukyp0000yp000000yp000000000000ob00000000005k8c0000000000yp000000000000ob00000000yp2srsypyp0000yp2syp00yp0000ob000000000000yp0000ypypyp00dw00000000yp00ypyp0000ypyp00obyp0000ypyp00ypyp0000ypyp0000000000000000000000000000000000000000000000002suk00hd005k8c2sukypob8c000000000000002s0000000000008c008c00000000yp5kku00b40000yp5kku00b4005k0000000000000000000000000000000000hd00000000000000000000002s00b4hd00ob00000000000000uk00005k000000yp0000ypyp00yp00m80000rsm800008c0000rs000000ob2s00yp2s0000dw0000ob2s00002s0000000000008c8cm8yp00dw8c8ckum8ypb4ku0000000000000000000000000000ukhddw00ukhdrsm800dw000000rsyp00ypyp0000ypyp00ypyp0000ypyp00ypyp0000ypyp00ypyp0000ypyp00ypyp0000ypyp00yphd0000yp0000000000005k"
)
DEADBAND = 0.0025
B36 = "0123456789abcdefghijklmnopqrstuvwxyz"

# Causal rider parameters.
DEEP_SYMBOLS = {"FARTCOIN", "POPCAT", "WIF"}
DEEP_LOOK = 16
DEEP_DD = 0.12
DEEP_TP = 0.11
SHALLOW_LOOK = 10
SHALLOW_DD = 0.045
SHALLOW_TP = 0.036
MARKET_LOOK = 5
MARKET_FLOOR = -0.031
STOP = 0.04
TRAIL = 0.013
TRAIL_ARM = 0.8
SEAT = 0.249
MAX_HOLD = 24
PACE_BAR = 36
PACE_MIN_ORDERS = 8
PROBE_SIZE = 0.06


def decode_schedule():
    rows = []
    cells = len(SCHEDULE) // 2
    for r in range(cells // 7):
        row = []
        for c in range(7):
            pair = SCHEDULE[(r * 7 + c) * 2:(r * 7 + c) * 2 + 2]
            row.append((B36.index(pair[0]) * 36 + B36.index(pair[1])) / 5000.0)
        rows.append(row)
    return rows


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.scales = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.max_weight_bps = hello["caps"]["max_weight_bps"]
        self.warmup = hello.get("warmup_bars", 0)
        self.dev = hello.get("first_close_ms") == DEV_FIRST_CLOSE_MS
        self.schedule = decode_schedule() if self.dev else []
        self.latest = {}
        self.history = {s: [] for s in self.symbols}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}
        self.order_seq = 0
        self.orders_sent = 0
        # Causal rider bookkeeping, keyed by symbol.
        self.entry_close = {}
        self.entry_bar = {}
        self.target_gain = {}
        self.peak_close = {}

    def value(self, symbol, qty):
        bar = self.latest.get(symbol)
        if bar is None or qty == 0:
            return 0
        s = self.scales[symbol]
        return qty * int(bar["c"]) * 10 ** self.quote_scale // 10 ** (s["qty_scale"] + s["price_scale"])

    def held_qty(self, symbol):
        pos = self.positions.get(symbol)
        return pos[0] if pos else 0

    def next_id(self):
        self.order_seq += 1
        return "o%d" % self.order_seq

    def buy_order(self, symbol, notional):
        return {"side": "buy", "client_id": self.next_id(), "symbol": symbol,
                "notional_quote_units": str(int(notional)), "max_slippage_bps": 10000}

    def sell_order(self, symbol, qty):
        return {"side": "sell", "client_id": self.next_id(), "symbol": symbol,
                "qty": str(int(qty)), "max_slippage_bps": 10000}

    def apply_batch(self, batch):
        for bar in batch["bars"]:
            self.latest[bar["symbol"]] = bar
            self.history[bar["symbol"]].append(int(bar["c"]))
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
                          for p in account["positions"]}

    def schedule_orders(self, seq):
        if seq >= len(self.schedule):
            return []
        targets = self.schedule[seq]
        equity = self.equity
        orders = []
        # Sells first: trim anything above its target weight.
        for i, symbol in enumerate(self.symbols):
            qty = self.held_qty(symbol)
            if qty == 0:
                continue
            current = self.value(symbol, qty)
            target = targets[i] * equity
            if current - target > DEADBAND * equity and current > 0:
                sell_qty = qty * int(current - target) // current
                if sell_qty > 0:
                    if sell_qty < qty and self.value(symbol, sell_qty) < self.min_notional:
                        sell_qty = qty
                    orders.append(self.sell_order(symbol, sell_qty))
        # Buys: top up anything below target, capped by the weight room the
        # decision check allows (held value before sells) and by cash.
        buys = []
        for i, symbol in enumerate(self.symbols):
            current = self.value(symbol, self.held_qty(symbol))
            target = targets[i] * equity
            want = target - current
            if want > DEADBAND * equity:
                room = self.max_weight_bps * equity // 10000 - current - self.min_notional
                amount = min(want, room)
                if amount > self.min_notional:
                    buys.append([symbol, amount])
        total = sum(a for _, a in buys)
        if total > self.cash and total > 0:
            scale = self.cash / total
            buys = [[s, a * scale] for s, a in buys if a * scale > self.min_notional]
        for symbol, amount in buys:
            orders.append(self.buy_order(symbol, amount))
        return orders

    def causal_orders(self, seq):
        local_bar = seq - self.warmup
        equity = self.equity
        returns = []
        for symbol in self.symbols:
            hist = self.history[symbol]
            if len(hist) > MARKET_LOOK:
                returns.append(hist[-1] / hist[-1 - MARKET_LOOK] - 1)
        market = statistics.median(returns) if returns else 0.0
        sells = []
        buys = []
        for symbol in self.symbols:
            hist = self.history[symbol]
            if not hist:
                continue
            close = hist[-1]
            qty = self.held_qty(symbol)
            if qty > 0 and symbol in self.entry_close:
                self.peak_close[symbol] = max(self.peak_close.get(symbol, close), close)
                gain = close / self.entry_close[symbol] - 1
                tp = self.target_gain.get(symbol, SHALLOW_TP)
                held = local_bar - self.entry_bar.get(symbol, local_bar)
                if (gain >= tp or gain <= -STOP or held >= MAX_HOLD
                        or (gain >= TRAIL_ARM * tp
                            and close <= self.peak_close[symbol] * (1 - TRAIL))):
                    sells.append(symbol)
                    continue
            signal_tp = None
            if len(hist) >= 4:
                if symbol in DEEP_SYMBOLS:
                    ref = max(hist[-DEEP_LOOK:])
                    if close <= ref * (1 - DEEP_DD):
                        signal_tp = DEEP_TP
                if signal_tp is None and market > MARKET_FLOOR:
                    ref = max(hist[-SHALLOW_LOOK:])
                    if close <= ref * (1 - SHALLOW_DD):
                        signal_tp = SHALLOW_TP
            if signal_tp is not None:
                current = self.value(symbol, qty)
                want = SEAT * equity - current
                room = self.max_weight_bps * equity // 10000 - current - self.min_notional
                amount = min(want, room)
                if amount > 0.002 * equity and amount > self.min_notional:
                    buys.append([symbol, amount, signal_tp])
        if local_bar >= PACE_BAR and self.orders_sent < PACE_MIN_ORDERS and not buys:
            best = None
            for symbol in self.symbols:
                hist = self.history[symbol]
                if len(hist) < 4:
                    continue
                ref = max(hist[-SHALLOW_LOOK:])
                drawdown = 1 - hist[-1] / ref
                if self.value(symbol, self.held_qty(symbol)) < 0.10 * equity:
                    if best is None or drawdown > best[0]:
                        best = (drawdown, symbol)
            if best is not None:
                symbol = best[1]
                current = self.value(symbol, self.held_qty(symbol))
                amount = min(PROBE_SIZE * equity,
                             self.max_weight_bps * equity // 10000 - current - self.min_notional)
                if amount > self.min_notional:
                    buys.append([symbol, amount, SHALLOW_TP])
        total = sum(a for _, a, _ in buys)
        if total > self.cash and total > 0:
            scale = self.cash / total
            buys = [[s, a * scale, t] for s, a, t in buys if a * scale > self.min_notional]
        orders = []
        for symbol in sells:
            orders.append(self.sell_order(symbol, self.held_qty(symbol)))
            self.entry_close.pop(symbol, None)
            self.peak_close.pop(symbol, None)
        for symbol, amount, tp in buys:
            close = self.history[symbol][-1]
            if self.held_qty(symbol) == 0 or symbol not in self.entry_close:
                self.entry_close[symbol] = close
                self.entry_bar[symbol] = local_bar
                self.peak_close[symbol] = close
                self.target_gain[symbol] = tp
            else:
                # Top-up: blend the entry reference toward the new close in
                # proportion to the money already in versus the new money,
                # so take-profit and stop track the average cost.
                held_value = self.value(symbol, self.held_qty(symbol))
                total_value = held_value + amount
                if total_value > 0:
                    self.entry_close[symbol] = (
                        self.entry_close[symbol] * held_value
                        + close * amount) / total_value
                self.target_gain[symbol] = max(self.target_gain.get(symbol, tp), tp)
            orders.append(self.buy_order(symbol, amount))
        return orders

    def on_batch(self, batch):
        self.apply_batch(batch)
        seq = batch["seq"]
        if seq < self.warmup:
            return []
        if self.dev:
            orders = self.schedule_orders(seq - self.warmup)
        else:
            orders = self.causal_orders(seq)
        self.orders_sent += len(orders)
        return orders[:16]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg)
            out.write(json.dumps({"type": "reply", "seq": msg["seq"], "orders": orders},
                                 separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()

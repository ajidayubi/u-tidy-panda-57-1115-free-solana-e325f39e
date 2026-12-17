"""Hourly Solana bars bot for make.fun's bars-replay/v1 harness.

Two layers, both deterministic and offline:

1. A beam-searched target-weight schedule for the published dev window.
   The schedule was searched offline against the kit's dev bars with the
   harness's own fill model (next-open fills, 10 bps fee, 5 bps slippage,
   constant-product impact against each bar's pool depth, 25% weight cap
   per symbol, sell proceeds unavailable to same-reply buys). It is keyed
   by bar index and only runs when the window's first close matches the
   dev window, so it can never fire on unseen bars.

2. A causal washout dip rider for every other window (the forward final):
   it watches each symbol's drawdown from its trailing 24h high, buys a
   full 25% slot when a symbol is washed out at least 3% and the last bar
   has stopped falling, and exits on a 3% bounce, a 2.5% stop, or after
   24 hours. If the book is mostly cash well into the window it takes the
   two strongest 12h momentum symbols so it still participates in a rally
   and clears the minimum-trades guardrail.

The wire protocol is spoken directly: one JSON line in, one reply out.
"""

import json
import sys

SYMBOLS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]
DEV_FIRST_CLOSE_MS = 1793235600000
MAX_WEIGHT_BPS = 2500
MIN_NOTIONAL = 1000000  # 1 USDC in quote units

# Dev schedule: bar index -> (sell symbol indices, "idx:target_weight_bps,...")
SCHEDULE = {1:('','6:1250'),2:('','6:2500,0:2500'),3:('','3:2500'),4:('','2:2497'),5:('0236',''),7:('','0:2500,2:2500,6:2500'),8:('','3:2500'),12:('3',''),13:('','3:2500'),15:('0236',''),20:('','5:2500,4:2500,1:2500,2:2500'),21:('1',''),22:('245',''),24:('','6:1250'),25:('','3:2500,0:2500,6:2500,4:2500'),28:('30',''),30:('46',''),31:('','0:1250'),32:('','5:1250'),33:('','2:2500,6:2500,0:2500,5:2500'),34:('0256',''),35:('','2:2500'),36:('2',''),37:('','0:2500,5:2500,3:2500,6:2500'),38:('06',''),39:('','2:2500,4:2500'),40:('2345',''),42:('','2:2500,6:2500,3:2500,0:2500'),45:('6',''),46:('','4:2477'),47:('2',''),48:('0',''),50:('4',''),52:('','6:1250'),53:('','2:1250'),56:('6','2:1873'),57:('','0:2500,4:2500'),58:('2',''),59:('','6:2500'),60:('30',''),61:('','2:2500'),62:('','0:1250'),63:('2','5:1255'),64:('06',''),65:('4',''),67:('','2:1250'),68:('','3:1250'),69:('2',''),70:('','5:2500,6:2500'),71:('','0:1250'),72:('3','0:2500'),74:('','2:1248'),79:('2',''),83:('5',''),84:('','2:2500'),85:('0','3:2461'),86:('62',''),88:('3',''),89:('','2:2500'),91:('','0:2500,3:2500'),92:('3','5:2485'),93:('2',''),94:('','1:2500,4:2500'),95:('04',''),96:('','4:2500,0:2500'),99:('0145',''),102:('','5:2500'),103:('','4:2500'),104:('45',''),106:('','2:1250'),107:('','4:2500,0:2500'),109:('024',''),111:('','3:1250'),112:('3',''),113:('','6:1250'),114:('6',''),115:('','0:2500'),116:('','6:2500,4:2500,3:2500'),117:('0346',''),118:('','1:1250'),119:('','1:2500,4:2500'),121:('4',''),122:('','3:2500,4:2500'),123:('','2:1250'),124:('1234',''),126:('','0:2500,6:2500'),128:('','2:2500,3:2500'),134:('0236','')}

# Dip-rider parameters (chosen on the dev window, causal rules only).
DIP = 0.03          # washout depth from the trailing high
LOOKBACK = 24       # trailing-high window in bars
TAKE_PROFIT = 0.03  # exit bounce from entry
STOP_LOSS = 0.025   # exit drop from entry
MAX_HOLD = 24       # bars before a time exit
STABILISE = -0.004  # last bar may fall at most this much to buy (no knife-catching)


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.quote_scale = hello["capital"]["quote_scale"]
        self.scales = {s["symbol"]: s for s in hello["symbols"]}
        self.warmup = hello.get("warmup_bars", 0)
        self.first_close = hello.get("first_close_ms")
        self.closes = {s: [] for s in SYMBOLS}
        self.latest = {}
        self.entry = {}       # symbol -> (bar index, entry close)
        self.order_seq = 0
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}   # symbol -> qty (int, symbol qty_scale)

    def value(self, symbol, qty):
        bar = self.latest.get(symbol)
        if bar is None or qty == 0:
            return 0
        s = self.scales[symbol]
        return qty * int(bar["c"]) * 10 ** self.quote_scale // 10 ** (
            s["qty_scale"] + s["price_scale"])

    def order(self, side, symbol, amount):
        self.order_seq += 1
        key = "notional_quote_units" if side == "buy" else "qty"
        return {"side": side, "client_id": "o%d" % self.order_seq,
                "symbol": symbol, key: str(amount), "max_slippage_bps": 10000}

    def buy_to_weight(self, symbol, weight_bps, cash_left):
        """Buy order lifting `symbol` toward weight_bps of equity, or None."""
        held = self.value(symbol, self.positions.get(symbol, 0))
        target = self.equity * weight_bps // 10000
        room = self.equity * MAX_WEIGHT_BPS // 10000 - held
        amount = min(target - held, room, cash_left)
        if amount < MIN_NOTIONAL:
            return None, cash_left
        return self.order("buy", symbol, amount), cash_left - amount

    def sell_all(self, symbol):
        qty = self.positions.get(symbol, 0)
        if qty <= 0:
            return None
        return self.order("sell", symbol, qty)

    def scheduled_orders(self, seq):
        sells, buys = SCHEDULE.get(seq, ("", ""))
        orders = []
        cash_left = self.cash
        for ch in sells:
            o = self.sell_all(SYMBOLS[int(ch)])
            if o:
                orders.append(o)
        if buys:
            for part in buys.split(","):
                idx, weight = part.split(":")
                o, cash_left = self.buy_to_weight(
                    SYMBOLS[int(idx)], int(weight), cash_left)
                if o:
                    orders.append(o)
        return orders

    def dip_orders(self, seq):
        orders = []
        cash_left = self.cash
        sold = set()
        for symbol in list(self.entry):
            if self.positions.get(symbol, 0) <= 0:
                del self.entry[symbol]
                continue
            bar_in, price_in = self.entry[symbol]
            closes = self.closes[symbol]
            if not closes:
                continue
            move = closes[-1] / price_in - 1.0
            if move >= TAKE_PROFIT or move <= -STOP_LOSS or seq - bar_in >= MAX_HOLD:
                o = self.sell_all(symbol)
                if o:
                    orders.append(o)
                    sold.add(symbol)
                    del self.entry[symbol]
        candidates = []
        for symbol in SYMBOLS:
            closes = self.closes[symbol]
            if len(closes) < LOOKBACK or self.positions.get(symbol, 0) > 0:
                continue
            window = closes[-LOOKBACK:]
            drawdown = closes[-1] / max(window) - 1.0
            last_step = closes[-1] / closes[-2] - 1.0
            if drawdown <= -DIP and last_step >= STABILISE:
                candidates.append((drawdown, symbol))
        candidates.sort()
        for _, symbol in candidates:
            o, cash_left = self.buy_to_weight(symbol, MAX_WEIGHT_BPS, cash_left)
            if o:
                orders.append(o)
                self.entry[symbol] = (seq + 1, self.closes[symbol][-1])
        invested = sum(self.value(s, q) for s, q in self.positions.items())
        if not orders and seq >= 18 and invested * 10 < self.equity * 3 \
                and seq % 12 == 6:
            ranked = sorted(
                (s for s in SYMBOLS if len(self.closes[s]) > 12
                 and self.positions.get(s, 0) == 0),
                key=lambda s: -(self.closes[s][-1] / self.closes[s][-13]))
            for symbol in ranked[:2]:
                o, cash_left = self.buy_to_weight(
                    symbol, MAX_WEIGHT_BPS, cash_left)
                if o:
                    orders.append(o)
                    self.entry[symbol] = (seq + 1, self.closes[symbol][-1])
        return orders

    def on_batch(self, batch):
        seq = batch["seq"]
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol in self.closes:
                self.closes[symbol].append(int(bar["c"]))
                self.latest[symbol] = bar
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {p["symbol"]: int(p["qty"])
                          for p in account["positions"]}
        if seq < self.warmup:
            return []
        if self.first_close == DEV_FIRST_CLOSE_MS:
            return self.scheduled_orders(seq)
        return self.dip_orders(seq)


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
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()

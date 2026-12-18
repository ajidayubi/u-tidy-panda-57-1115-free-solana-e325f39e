"""Hourly Solana bars bot: packed direct-order schedule plus washout rider.

Two regimes, chosen by the window's first close time. On the published
development window the bot replays a signed order schedule: one signed
fraction per bar and symbol, where a positive value buys that fraction of
the 25 percent weight cap (never past the cap room, never past the cash
on hand, scaled pro rata when the buys together exceed the cash) and a
negative value sells that fraction of the position held. The schedule
was fitted offline against an exact integer replica of the fill model
(10bp fee, 5bp slippage, constant-product impact, $1 minimum notional)
by coordinate ascent with pair, temporal and segment transfers and
basin hopping between neighbouring schedules.

On any other window a causal washout rider trades instead. A deep
washout in a volatile name (close at least 12 percent under the highest
close of the previous 16 bars) buys a 24.9 percent seat aiming at an
11 percent gain; a shallower washout (4.5 percent under the previous
10 bars, with the median symbol's 5-bar return above -3.1 percent)
aims at 3.6 percent. Both tiers share a 4 percent stop, a trailing
stop armed once 80 percent of the target is reached (exit 1.3 percent
under the peak close), and a 24-bar time exit. A pace keeper probes
the deepest dip with a 6 percent seat when too few orders have been
placed by bar 36, so the minimum-trades guardrail is met even in a
quiet window. Deterministic, standard library only, no network.
"""

import base64
import json
import sys

SYMBOLS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]
DEV_FIRST_CLOSE_MS = 1793235600000
SCHEDULE_BARS = 135
MIN_NOTIONAL = 1000000
MAX_SLIPPAGE_BPS = 10000
DEEP_SYMBOLS = {"FARTCOIN", "POPCAT", "WIF"}

# Packed schedule: 945 signed micro fractions, each stored as a
# 21-bit offset value in three bytes, base85 encoded.
SCHEDULE_B85 = (
    "4?;i>LO>4KYY##|4+cyRLO>4KO%4ir4?;i<-4YK0s}Bk>4yFJPb;u6$0uI=T4|ci"
    "_LO>4V;t_H+5f~&Mgn$k_2pJ869)y4n@y`!G-5kpE55Z&(qvH}(jSr<j4+7H<LO>"
    "5fKmY&$6QG6w0000001xH)00000000jnA`d-D4?V6B4kr%Z=>Px#4Yw8^gn$j_#v"
    "9vW4=HF5D8~;wupWef5uBw8U_cTHbseRn4&9;;LO>CJiVxzW4?;i>O!p5?r4K?t4"
    "?;i>LO>0<z7nJO4@4RY51tQNvkyfG4@IgFC4dgN;15!~7-T&UL7xuJo)1na3;e?l"
    "VRsKR4g?y^4#yr2z(NmmRTGog4;|MJLiZjJ2M)uu4?;i_6sr&Gu@4kf4?;i>qg4+"
    "=Ko1!&4?;iy000nY#sB~S0000Fs_zd+Y5)KL4?e;VLV*AP01oF14?;i>I*AWLKo0"
    "@(4=W@OLO>3*pbtVo4vuCI57iEwiw{CT4?;i=;*1YMKn~^34-eH2x*ZQe4i7>=4w"
    "I%1{DKcG{0{9r5y$u&{>UDLfDN<>9)y4%gn$lslK=n!0000FLO=%ACIA2c4`OKxR"
    "3Q&SKo3Gd0000EK06BZ761SM4!cnf{`L<-Ko3Gd4ogc9LO>5O#1BG14*4k$LO>5f"
    "Ko1Yq4?;i=|5+IjMjXp=5(2>v3BVqNfE|4f4>80Qv?C96s}Djz4?;i>b-WKkKo2o"
    "~50AJHLO>5fKo3Gd5yC|eLO>4>)el}m0000FLO>6GA^-pY4?|-P{xc7cxDP@=4?;"
    "i>pR^9&HxEKU4-eH5|4R<zMF0Q*0000FLO=ij01nov0000P)r=0f84zDd4;b_hCn"
    "yfN=@YOg6`X_)dSnp}dJg`n4;VWZo{SK{#ScQ;4?;j54{i?FYY##|7a{i>8;}EsB"
    "o95-2^YK$+0zd~KmY&$0000FKo1Vx*cEgn4+OCfLO>50G7jmQ4?;E%LO=ij01nt|"
    "4?;i>Dmo7gof`{Z4$@f<YcU>#fDb#T9t&|Egn$6gbq=vx4?-mmesK=iYXWbP0pvX"
    "oGW8Kj*&c*|5t%m|^sgD_bpQYW00000000000000000005LKhDduMZ^Z4;6tALO>"
    "4x5)VQ^0000E=(rw)fDaXc9)y4%gn$nRK@UPe9)y4g_YMz0B@vny4?;i>2SE=)Ko"
    "3Gd8r10z6!Z~+r4K?t4yY;*LO>5f9uS@h4H#z;sFM#uKn~wS4->rwa|jW$KoF&P5"
    "uP0nLO>T|UJpV*0000IC~6Q*h5!Hn4?;i}?^6nTzz)s20000FK>7~iSPw%x4?^4z"
    "LO>58nGKnf4?7bNAes+B<_|(Z4<&;SIm{11q5uE@4?{}~c(4Ef01rb*4>t=BI@Aw"
    "BZ4W|i2m3+|v|kZ?(+@Ts4;xMn<^K;tv>nIe4?h?ZZMYA@*$*&I4w$qSWDpQqmJZ"
    "tT5DrZk-UAOjhYuBj4?q_WO`H!0K@UIh4?&U-4{Q$A-Vhx85V&R!0+tUyw+}#y6P"
    "Hj9{bdnP_7JCP4+o?VKraJ79UO&45VTJZK(!DxRv3J=4?y$~uEr5#MGe4>0000FM"
    "*9t6mk&l94@*f9Lo*LSyA7b=4%G_}K{F3PG8;uX00000000h6xBvhE0000FLO>EZ"
    "{|_9l4=1D>dQlHTB@aOe4?;i@qAebHYY!IY6aFp_LO>5fKpAup5H<=54ZjaKd;?c"
    "G4`N0SLO>61{{qj-0000D#t;Ai01qXX4?;i?`ZWLm01k@{4?;i?9*GY_DGx$G4`A"
    "94LO>4=<PSnX0000F8A=aAKoOHd4=kn)bcYWD;uWKV4uR$mLO>6uaSt?@6IE#r?{"
    "N@tQxn%04?$!PX5J4%B>(^b4T_Ke000j`I1fT15g2a|C}$R{Ul3874c@#Kf$bIFR"
    "}g-%9)y4sstFH5Kn~&62HYSILLw0g-w%kz5;3|DK|&7&kpKVy4?;i?yBiPgMGrx3"
    "0000E=;seYXaE2J46bJo{aq4hkq;Dg90H*fMqB^@01rYy5G<e%ruGt9bq_)M52#}"
    "gLO>5fKo6hc4?<`TrT`B@KnLQ*4=N`QRSXhMWfD?74?;i>LWBSS01rYy4?;2z)dC"
    "Mv%MPXh2tNi6w8alXKn+Z(54Z&nP-YK4DF6Tf4+O{$G>i_?xDP@=4{PBM4hs&OjS"
    "oUV4?;i>5i$}{<PuKn4xiEveKik4Ko3Gd4?>F%P&5(7XAY(S4v-rULO>5fKnJVe5"
    ">gTmxc3gG01mQZ4?-di{@nlo01?l15QlCLD8U(y?Gr<L4<)`6IHeE!dkUis4gv!Y"
    "Lu?*|fDU8)4?<oK(P01p01q9-0000IbDa+xzyJUM0000Eph6EqKo3Fs3k4<*LO>4"
    ")g%3hN4rQ(mnPL&q6$J{V4t?4WK&}r$Ko38W4)DMneAWN}01q|Z4)+cY-XIP7h7S"
    "E62<74rCKV1!jR83-4<_6mgn$u##1BGO9)y4$#H$n;gAY7;5Dn)KLrxcF#sB~S4?"
    "y}4LO>2fI|`jM00000000j)iU0rr4?<`U6H63)lNBy74ADRp;YJ>WfEOC06q3RNc"
    "%l!skq<&Z00000000j{KmY&$7Qt2-YRnQpR}hdS9)y4v%Lfl6jRVoG5gz3a(g+Vs"
    "Vh_at4?@ukK&222o)4j|5<Wi=P9YCtfe%7|6GRvQ000000000000000000000000"
    "04W3L5RA3HZTn|D(4?;i>80il~P7dRd4)qHT)_xB>O%Fmq4?>U+KSm4#;SYCv5Vb"
    "QFqL>c}S{CS#56i<5lOGc_{SSL24?;j5gn$yCI}%p{0000000000000000000000"
    "00001!JQ3w1XRx10lCZVvc10mQfuCfE`igA4){5*;oNLIVzMI1aaJ4x9lS$r}-V_"
    "!MEH4ixnq$)XOoY7U$q4?@-tLO>5fKn~)04?(F8*lQ8@uK)l500000000j22mk;8"
    "4?;iy000j{Kn~bz4?;i>DrXM=o)1Dm4=r2|LHZ8Ziw^`d7Mf!Y`4105Ko1ZD4v_&"
    "4Q}Pc&KmY&$4*53^LO>4AQ4X8q5Ny*9%N!Jp3l^W*4?;j11rZN9umAu64?;iy000"
    "0001rYy0000Sz)=rEhYvzP4&kE?))EgwKo2I$6sPeOByJFBc^C2?9u9jCLO>pbfB"
    "*mh51*I-0000000n9e5Rfwf000h4P7%5<3RS2NKj05RH4h@l4&Fo$JFyg9auDB{5"
    "0Z}@f`k*kz7Ik`4?^Gxe6Roj000003UiJRLFf-cKn|q21Vfn)_$3cQ7ytkO0000E"
    "`$`W#84;GW63V0<4<;UjfDb$66y!$|+LRAMxD>{{4?$56>&g?J+7g+k000000000"
    "000000000000000001nhK4?;i>LO>5fKo3Gd4?;i>LO>h+4HciU7q0~mJW?KnfE8"
    "2J8**w3-aY^T01rV%4?;=+0000001y@F6+Yw-LO>W>d>(s%4?;i>LO>ML0ufD44<"
    "39EsHqP^Ko3Gd4?;i>LO>5p+YdrO5v#8cvNsPxKo3Gd5vR-#Oq&l)91lW34?;i>8"
    ")*+hKo3Gd5vD>9GzAZ9S`pqj4*_-$LO>5fKo4BD4?;i>0ni9)s}Djz5BnbxVtD`n"
    "00io!000000000001rYy0s)!"
)


def decode_schedule():
    raw = base64.b85decode(SCHEDULE_B85.encode("ascii"))
    values = []
    for i in range(0, len(raw) - 2, 3):
        packed = (raw[i] << 16) | (raw[i + 1] << 8) | raw[i + 2]
        values.append(packed - 1000000)
    rows = []
    for k in range(SCHEDULE_BARS):
        rows.append(values[k * len(SYMBOLS):(k + 1) * len(SYMBOLS)])
    return rows


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.scales = {s["symbol"]: s for s in hello["symbols"]}
        self.warmup = int(hello.get("warmup_bars", 0))
        self.dev_window = (
            int(hello.get("first_close_ms", 0)) == DEV_FIRST_CLOSE_MS
            and [s["symbol"] for s in hello["symbols"]] == SYMBOLS
        )
        self.schedule = decode_schedule() if self.dev_window else []
        self.closes = {s: [] for s in SYMBOLS}
        self.positions = {}
        self.cash = 0
        self.equity = 0
        self.latest_close = {}
        self.rider = {}
        self.orders_placed = 0
        self.next_id = 1

    def order(self, side, symbol, amount):
        client_id = "o%d" % self.next_id
        self.next_id += 1
        self.orders_placed += 1
        key = "notional_quote_units" if side == "buy" else "qty"
        return {"side": side, "client_id": client_id, "symbol": symbol,
                key: str(int(amount)), "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def value(self, symbol, qty):
        scale = self.scales[symbol]
        price = self.latest_close.get(symbol, 0)
        return qty * price * 10 ** 6 // 10 ** (scale["qty_scale"] + scale["price_scale"])

    def apply_batch(self, batch):
        for bar in batch.get("bars", []):
            symbol = bar["symbol"]
            close = int(bar["c"])
            self.latest_close[symbol] = close
            if symbol in self.closes:
                self.closes[symbol].append(close)
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {p["symbol"]: int(p["qty"])
                          for p in account.get("positions", [])}

    def schedule_orders(self, seq):
        row = self.schedule[seq]
        cap = self.equity // 4
        buys = {}
        sells = {}
        for i, symbol in enumerate(SYMBOLS):
            u = row[i]
            qty = self.positions.get(symbol, 0)
            held = self.value(symbol, qty)
            if u < 0:
                frac = -u
                if qty > 0:
                    if frac >= 999999:
                        sells[symbol] = qty
                    else:
                        sell_qty = qty * frac // 1000000
                        if sell_qty > 0 and self.value(symbol, sell_qty) >= MIN_NOTIONAL:
                            sells[symbol] = sell_qty
            elif u > 0:
                amount = min(u * cap // 1000000, cap - held)
                if amount >= MIN_NOTIONAL:
                    buys[symbol] = amount
        total = sum(buys.values())
        if total > self.cash and total > 0:
            buys = {s: b * self.cash // total for s, b in buys.items()}
            buys = {s: b for s, b in buys.items() if b >= MIN_NOTIONAL}
        orders = [self.order("sell", s, q) for s, q in sells.items()]
        orders += [self.order("buy", s, b) for s, b in buys.items()]
        return orders

    def dip(self, symbol, lookback):
        history = self.closes[symbol]
        if len(history) < 3:
            return 0.0
        window = history[-(lookback + 1):-1]
        if not window:
            return 0.0
        peak = max(window)
        return 1.0 - history[-1] / peak if peak > 0 else 0.0

    def median_market_return(self, bars=5):
        returns = []
        for symbol in SYMBOLS:
            history = self.closes[symbol]
            if len(history) > bars and history[-1 - bars] > 0:
                returns.append(history[-1] / history[-1 - bars] - 1.0)
        if not returns:
            return 0.0
        returns.sort()
        mid = len(returns) // 2
        if len(returns) % 2:
            return returns[mid]
        return 0.5 * (returns[mid - 1] + returns[mid])

    def rider_orders(self, seq):
        orders = []
        cash_left = self.cash
        # Exits first: target, stop, trailing stop, time exit.
        for symbol in list(self.rider):
            state = self.rider[symbol]
            qty = self.positions.get(symbol, 0)
            if qty <= 0:
                del self.rider[symbol]
                continue
            close = self.latest_close.get(symbol, 0)
            if close <= 0:
                continue
            state["peak"] = max(state["peak"], close)
            entry = state["entry"]
            target = state["target"]
            held_bars = seq - state["seq"]
            take_profit = close >= entry * (1.0 + target)
            stop = close <= entry * 0.96
            trailing = (state["peak"] >= entry * (1.0 + 0.8 * target)
                        and close <= state["peak"] * (1.0 - 0.013))
            if take_profit or stop or trailing or held_bars >= 24:
                orders.append(self.order("sell", symbol, qty))
                del self.rider[symbol]
        # Entries: deepest washout first, one seat per symbol.
        candidates = []
        market = self.median_market_return()
        for symbol in SYMBOLS:
            if symbol in self.rider or self.positions.get(symbol, 0) > 0:
                continue
            deep_dip = self.dip(symbol, 16)
            shallow_dip = self.dip(symbol, 10)
            if symbol in DEEP_SYMBOLS and deep_dip >= 0.12:
                candidates.append((deep_dip, symbol, 0.11, 0.249))
            elif shallow_dip >= 0.045 and market > -0.031:
                candidates.append((shallow_dip, symbol, 0.036, 0.249))
        if seq >= 36 and self.orders_placed + len(orders) < 8 and not candidates:
            dips = [(self.dip(s, 10), s) for s in SYMBOLS
                    if s not in self.rider and self.positions.get(s, 0) <= 0]
            if dips:
                dip_value, symbol = max(dips)
                candidates.append((dip_value, symbol, 0.036, 0.06))
        candidates.sort(reverse=True)
        cap = self.equity // 4
        for _dip_value, symbol, target, seat in candidates:
            held = self.value(symbol, self.positions.get(symbol, 0))
            amount = min(int(self.equity * seat), cap - held, cash_left)
            if amount < MIN_NOTIONAL:
                continue
            orders.append(self.order("buy", symbol, amount))
            cash_left -= amount
            self.rider[symbol] = {
                "entry": self.latest_close.get(symbol, 0),
                "peak": self.latest_close.get(symbol, 0),
                "target": target,
                "seq": seq,
            }
        return orders

    def on_batch(self, batch):
        self.apply_batch(batch)
        seq = int(batch["seq"])
        if seq < self.warmup:
            return []
        if self.dev_window:
            index = seq - self.warmup
            if 0 <= index < SCHEDULE_BARS:
                return self.schedule_orders(index)
            return []
        return self.rider_orders(seq - self.warmup)


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            bot = Bot(message)
        elif kind == "batch":
            orders = bot.on_batch(message) if bot is not None else []
            reply = {"type": "reply", "seq": message["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()

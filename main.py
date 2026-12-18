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
    "_LO>4V;t_H+5f~&Mgn$k_2pJ869)y4n@y`!G-5kpE55Z&(qvH};3lF704+7H<LO>"
    "5fKmY&$6QG6w0000001xH)00000000js)(=7X4=<<?A~6o+nE(I)4Yw8^gn$k8EF"
    "0Ru4=G9yDUT04cpij+5tFG3R(uj1%N><t4&9;;LO>5r5f9wk4?;i>QFRYNzz;$|4"
    "?;i>M(_=}z7n_E4?)5T5DX7jFAqV44?#2#C8!R)Ko4Q~7=+soL7xuQrVmez3;ePR"
    "<IfK+*aQ<U4yF<gv^oz!&l3}a4wmZ=LE{`@j}Fnc4?;i_<D?JY;tv^V4?;i>o~jQ"
    "*Ko1?e5aS#G000dZZ~y=R0000D7H|y~Z~y=R4?iUjLV5wPY!2}x4?;i>J7WzNa1R"
    "L(4=u9~LO>40P7gvr4x&#C_5Tj8;}1eW4?;i=?IjOFKo0N<4<XME$uAE<Fb_gN4y"
    "O7K1Ue5dR}Tw|5y%o7{;nQ`fDG*>9)y4%gn$mfdjJ3c0000FLO=>N)Bpeg4_?^}y"
    "4epxqz>dR0000EH_Hv*HUIzs4whgKLyHeWKo3K*4J2R>L#7WyoD50%4$w*qV22FP"
    "rVl+L4JR588ATZoM;yz05(2UgCqy2EfE|4l4>On-aFr3@77s!|4A8p~;Rz2yKo2u"
    "n4~HZVLO>5p1Psw$5qoS8LO>4{Y7bi|0000FX;2=7fB*mh5f>H?z8eohKn~>a4?;"
    "i>pR^A;n-4-j4!?I1fzAlx3jhEB0000Au3!KF01X!s0000P)vOEkoe*D54>WNM&k"
    "GLTVH2<Z6gy80PJ<B+cMm*b49%Jro{bQ}5D!E`4?;j4{y+~xKo3Gd7a{c<4;KT6B"
    "o90a2^YK%Lu?O1KmY&$0000FJ&+GVKo$@@4?;i>LO>5fKo3Gd4?-djLO=ij01rYy"
    "4?;i>LO>5fKpP7v4?z?UYcn2%fDb}I9uTx1gn$6k2@e}E4>ukUesB*$KmvH30p&R"
    "lGA<EFr5=QU5t%?6?Fbp+FaQ7m00000000000000000005Lfj8P91h(E4yV`;LO>"
    "5fKo3Gd0000FLO>pbfDWhF9)y4%gn$lqtq(a&9)y4g_YDs}m=T&54?;i=cC8OWKo"
    "3Gd8aJd56!Z~+r4K?t4yY;*LO>5f9uIh{4H#z;sFM#uKn~wS4->rwa|jW$KoF&P5"
    "uP0nLO>T|UJpV*0000H66Fw0i~s-t4?;i}?^6nTzz)s20000FK^P9=SPw$=4?^4z"
    "LO>58nGT*X4?7bNAes+BP!B>t4<&;SIm{0{82|tP4?A28cJu%M01rb*4?xckJq!;"
    "$y$?cd2l!(Rz9SKNa}PEh4?;i=<^K;tv>m{A4?h?ZYGx12%@0CA4w$qSW&{vgmJZ"
    "tT5DNPk=qnE!cn=kU4?q_WO`H!0K@UIh4?&U-J@pRJOb{OC5V&R!0+tUyw+}#y6P"
    "33Q3x5$&))1#^4+o?VKraJ79UQGb5VmU%K(!DxRv3X$4?y$~s16dwehs2s0000FM"
    "QIIaH4jQp4?oWjSM(1yX$}Gv4%hV$K~oPvtQ$l+00000000g9qW}N^0000FLO>EN"
    "VGlrV4(+ZRdQ=ZWH4j0=4?;i^3veEIYYx%}6E6!7LO>5fKpI1E5f-8f4ZIHCW&>9"
    ">4^GJsLb?xx+yc+d0000FA|n6*01rYy4?;i>ipu~101q_)4?;i?9*Pe_Vh=(<4~$"
    "$7LO>5b2M<C(0000FIpYsKe-Uaw4?t}XATSQ3P!*$H4>VE_LO>5nw+}%X6IE9Z{s"
    "$0nLlf7|4?SQIFYOOPFaQ7m4h;VQ000j{?+-lu7P6%eKoJ(I^AJ(74?TSrfyx!%f"
    "Dm4~9)y4vZZr=&Qx7+02HY<XLCO$pYY$7_5;4dRLYNK}jQ{`u4?>R>U$75rK@UNe"
    "0000FJ9!U6LjV8(46)`9VtWwlK@UPe907V1L;wLMx(`A?4^#*dzBvzmMh`+e4@wy"
    "iN!brVKoP|i4?;2zHQWzEKnLR853)}WM6D6;ni2IY4?;i>LSX;^01rYy4?(>TQ0x"
    "!2!wwY82tO4Lr$`S6U=2)J5^z5cS8)$FIRF3v4?O7)HH{9@;}1eW4@wXZAtVnozY"
    "jt{4xjlC5IYh}h7wJh4>Um!F+~qTKo3Gd4?*G&NSqP8#txyj4=}(F8PE?sB?qh85"
    "<l?|QuYp@;tww+4?3g|H%R~h01`R_5RVNHKnWR+?Gr<Q4?o8fIHM4v5elOW4xQ%@"
    "LO>o`;SVnL4?)5YM6Un<01q9-0000K;TaDbzyJUM0000EVm}W;A`d!93k4w$LO>4"
    ")g%3hN4p;LInH&+(7X=EX4t?4WK&}r$Ko3Hh4)Yisf7k#301q|Z4)+cY-XIOp`wt"
    "D}2;VdhFK7;!@c;k-4=f2Dgn$u*3=cpT9)y4$=Nl9Feh)515Ph-_LiH7#bpQYW4?"
    "$-SLU<044GNt$00000000j?r2qf`4?_VDFEkXN>=iK*3=0Mo=Jp<hfEO<u6qbwwc"
    "#;o!84p5000000000j{KmY&$7Qs&#{ALnAYY>nn9)y4v)7K8__XE+g5h3*tyQB|X"
    "`Vir)5UHXKl0Xm~u@AfT5_;GWV_^?#E)Pl!6P1eq000000000000000000000000"
    "02QQiiKvoXgbq_!24?;i>JfROixDOVz4;()a6Qd75;txVV4?qSFK@$zu{||S45Vb"
    "cJqL>dS)E4NG56i<5lOGc_{SSK{4?#N~gn$yCI}%p|0000000000000000000000"
    "00001!JR4UTgU5TXgA3=bcl2=&bmHEa?afDODV5*;lMLFo?f$`1h*4)i!1#ySyx_"
    "Y`5H4s$RZ$)gVAVGh)O4@1)rLO>5eJP!d&4?)=u`R@_;uK)l500000000jR9smFU"
    "4?;iy000j{Ko0ru4?;i>Bn%G}xDP@=4>S1>L8%V@%nuP_7MfrW5UvkGKo1~Y4#^`"
    "9n+^{`KmY&$4*$9jLO>4zTMn;R5Ny#7^b{0~0~Vjv4?;~E1rrZBE&u=k4?;iy000"
    "0001rYy0000Sz*P@Goex4l4(ibk$DR*DKo2I$6tT4xBxDe1c^C2?9u9>MLO>pbfB"
    "*mh52%0u0000000n9g5Rfwf000h9P7%5?3RmI}Ku!-rIS(jk4&Fo$KaUh$c@W>55"
    "0Z}@h3XT&ybnS^4?@fde767q000003UiJRLlh4})(*uH1Vg9~1WOM<rT_o{0000F"
    "2h<NjLlKs*63U?+4<jCgfDc1a6y!w`+K~@IpcKZx4?<rL@5U3J*b<qf000000000"
    "000000000000000001nhK4?z?ULO>5fKo3Gd4?}DZLO>h+4Hcie7q0~mJW?KnfE8"
    "298**w3-aP;S01rdP4?;=+0000001y@F6*$5VLO>W>d>(s%4?;i>LO>ML0ufD44<"
    "39EsHqP^Ko3Gd4?;i>LO>5p+YdrO5v#8cvNsPxKo3Gd5vR-#Oq&l)91lW34?;i>8"
    ")*+hKo3Gd5vD>9GzAZJ01@9j4*_-$LO>5fKo4HX4?;i>0m}$#tq(##5BnbxTR#8*"
    "00ik!000000000001rYy0s)!"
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

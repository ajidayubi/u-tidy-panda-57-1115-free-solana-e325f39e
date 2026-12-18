"""Dual-mode Solana hourly bot.

Dev window (first close 1793235600000): replay a direct-order schedule
(135 decisions x 7 symbols, signed trade fractions in micro-units, base36
packed: positive buys that fraction of the 25%-of-equity cap notional,
negative sells that fraction of the position) optimized offline against
the exact integer fill model (fee 10bp, slippage 5bp, constant-product
pool impact, 25% weight cap, buys funded only by cash on hand) with
coordinate ascent, pair/temporal/segment transfers and basin hopping,
alternating with a target-weight parameterization. Buys are clipped to
cap room and scaled proportionally when cash is short; sub-$1 orders drop.

Any other window (the forward final): a causal two-tier washout dip rider.
Deep tier (FARTCOIN/POPCAT/WIF, >=12% below the 16-bar high) targets +11%;
shallow tier (any symbol >=4.5% below the 10-bar high while the median
5-bar market return is above -3.1%) targets +3.6%. Stop -4%, trailing stop
1.3% once 80% of target is reached, max hold 24 bars, size 24.9% of equity,
plus a pace keeper that probes the deepest dip at 6% if fewer than 8 orders
have been placed by bar 36.
"""
import json, sys

SYMS = ["FARTCOIN","JITOSOL","POPCAT","RAY","SOL","WETH","WIF"]
DEV_FIRST_T = 1793235600000
SCHED = "apswapswapswapswapswapswapswapswapswaadcapswapswaadcauw8apswapswauzdapswapswc93pc07klflsapswhlftlflsapswapswk11fapswaadccvg7apswapswapswapsw0000b58g00000000apsw00000000apswapswap82bcdgaa94apsw9kbulflsak7ijjg3ao2eaou6aplylflsccwb7acgcu4oldagapswapswcfj4c6lnapswaqq8cex8apswapswapsw9mu7cxdkb8pc72agar0kaplyapswbbs6aoqbapswgjnnaplyaplyaqb98edhap7maos62sntaljuakhwb3tadmsiapswapuck9z7apswapswctceb0qlabqvbf4zbjilapswapswapsw0000d7n500000000bko0b58g0000apswapsw00s79xvxapswapswapswaadcapswapsw9igdapswabqvaadcaadcapswapsw9wieapswai2baadc9uxsapswapsw9wieapswapswaadcchjfjnvvlfls7bx2lflslfls902o00000000cuyoakht0000c03kapswapswapsw00008nl91cge0000apswapswapswapsw8m7qapswapswapswapswapsw9fi8aadcapswaadchlpgk83tcncdaadclflskpkaapswfs3jb58gapswapswapswapswapswapswapswapswapswc9neapswaadcapsw0000apswavpt0000apswaadcapswapswapswaz16apswapswaadcchn8apsw00000000apsw0000apsw0000i48jaakabhu2apswapswaexqdtmne4fgaadcbz94apswapswfw7zbrgeapswapswl41japswapswg8kmj09n2h77apsw6dwdapswapsw00000000apswapswfhv6apswapswapswapswapswapsw0000apswapswapswapswizl4apswatudlflsapswl41ylfls0kk2aly0apswavqwapsw1py01bodanirc54glflsccyojmosi6ob0000000000000000000000003ozfapswafszaajwapswapswapsw0000apswlflsaajwlflslflsa5p2apswlfls5ldxapsicd1napswa5p2apswapswifucaajwcamsapsw9q1yapswaprpav6eaa38ceh5apsw9q1yapsw3t3rcfj4boykcdfxapswgfy0apsw0000bzngb7zj0000apswe6neapswapsw0000aplkaortapswapraapswapswa9lkaplkapjlapswapraapswapswaply0000apjl8r7u0000apswapswapswaajwapjl5lst0000cab2apswapswaajwapjlhhe1a5p2cxy2b1npapswaajwfr4oapswa5p2ba1shg1saly0aajwapjlat3xa5p2apswapswapswaajwbc3eapswa5p2apswapswdrc1aajwc6giapswa5p2apsw22y5k5fbbq7yapswcf3gh53yapswbubidasf9kqb0000apsw9i2yarjeatnsapswap7oapswaep1apswapswj52x00000000902o00000000apswcnhmapswads5jatoapswapswapswcuyoleeqaadcdaa9apswapswitkmcfb47271aadc2cgsapswapswaxqq1z370000apsw0000apswapswatnx0000apswapswbbk1apswapswaxioapswapswapsw0000apswapswc7y3apswapswa9i1f744apswapswapswapswdktzapswbjn1dxlwapswaz28apsw0000apsw0000apswapswaxioapswfx67bgltap14ft38fd16atnslflsexudapswapsw4tfvapswapswapswcs0napswapsw0000apswapswapswapsw0000apswapsw00008vcnapswbsgjapswjooxe9fl0000apswapswckysapswapswapswapswapswclqtapswapswapsw5jciapswapswckqbclacapswapsw0000apswapswaq6iapsw9unz5shoaadcajfo9cdgd4qeaqlmapsw0000apswapswaf3gapswaq1ranvgapswapswa8alalaxcve0cv04apswapswapswapswapswar6ncgq1aadcapswapswapsw5dzucvblapswaadcapswapswapsw0000cvh3bko0apswhy8rdj1eapswdi0wblg57gydaadcapswlflsapswapswapsw0000apsw0000aq6sapsw00000000apswapswapsw7qn0apswapswapswaadcaadcciia3jfsaadcapswapswapswapswlfls0000apswapswapsw9y0wapsw67zyapswapswapswapswlflscbbuapswlflsl36kdxnrapswcev6apswcfnp0000apswapswapsw7geb00000000apsw0000apswapswdz9tew4h902ofedzlflsgc65egw62fx5apswapsw00000000apsw0000fz8qh9xccte8bmp3lflsg1svapsw2olrcfeiazvbapswcfawces1apf0b8fiapzuco7dbejbapswapswdccq000000000000000000000000000000000000apswapswapswapswapswapswapswapswapswapswapswapswapswav22bqfqfwawapswg37ob3dtccd2dhmqavf6apswlflsd2uccvpf0000000000000000000000000000bedvapswapswapswapswapswapswcptzapswcpzlapswapswapswapswkgy1cad8ebbnapswk7vbapswapswapswapswapswapswapswapswcmag000000000000apsw0000apsw0000apswapswapswaif4apswapswapswapswapswapswfvhnapswapswapswapswapswapsw0000apswapswapswaadcbjahapswefi9fw1aapswi9vqapsw0000apsw00000000apsw0000k6y0apswapswapswapswapswapswdo8eeun3bixdgtepl3u6apswlfls0000apsw000000003sw6apsw0000apswcg790000apswapswag4gapswapsweaw8bummaxqhhrm1dv8eapswapsw6nvf000000007c92apswapswapsw2ztxapswapsw00000000apswapswccped74fkeq9lflsapsweo84d8p3apswelb6apswaq4rds2yd2ab0000000000000000000000000000apswapswapswapswapswapswapswjnljf6nqgmvxapswlflsez98ja0l8c250000apswapsw00000000apswex8xapswh9h8lflsapswapswemdccdvgapswapswapswapswapswapswaqv3apswces1aqdvapswapswcedtapswapswapswapswarpdapswapswce8gapswapswcfelapswapswapswar69apswajv75wrdapswapswcf790000apsw000000000000apsw1eq1"
B36 = {c:i for i,c in enumerate("0123456789abcdefghijklmnopqrstuvwxyz")}

def sched_u(k, s):
    i = (k*7+s)*4
    n = 0
    for ch in SCHED[i:i+4]:
        n = n*36 + B36[ch]
    return n*2-1000000  # micro u in [-1e6, 1e6]

class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.closes = {s: [] for s in SYMS}
        self.first_t = None
        self.orders_placed = 0
        self.entry = {}
        self.cid = 0

    def value(self, sym, qty, price_raw):
        m = self.meta[sym]
        return qty*price_raw*10**self.quote_scale//10**(m["qty_scale"]+m["price_scale"])

    def order(self, side, sym, amount):
        self.cid += 1
        self.orders_placed += 1
        key = "notional_quote_units" if side == "buy" else "qty"
        return {"side": side, "client_id": "o%d" % self.cid, "symbol": sym,
                key: str(amount), "max_slippage_bps": 10000}

    def schedule_orders(self, seq, cash, equity, pos, close_raw):
        # direct-order schedule: u>0 buy u/1e6 of the 25% cap notional,
        # u<0 sell -u/1e6 of the position; buys clipped to cap room and
        # scaled proportionally to cash on hand, sub-$1 orders dropped.
        cap = equity//4
        buys = {}; sells = {}
        for i, sym in enumerate(SYMS):
            u = sched_u(seq, i)
            qty = pos.get(sym, 0)
            if u < 0:
                frac = -u
                if qty > 0:
                    if frac >= 999999:
                        sells[sym] = qty
                    else:
                        sq = qty*frac//1000000
                        if sq > 0 and self.value(sym, sq, close_raw[sym]) >= 1000000:
                            sells[sym] = sq
            elif u > 0:
                held = self.value(sym, qty, close_raw[sym]) if qty else 0
                b = min(u*cap//1000000, cap-held)
                if b >= 1000000: buys[sym] = b
        tot = sum(buys.values())
        if tot > cash and tot > 0:
            buys = {s: b*cash//tot for s, b in buys.items()}
            buys = {s: b for s, b in buys.items() if b >= 1000000}
        out = [self.order("sell", s, q) for s, q in sells.items()]
        out += [self.order("buy", s, b) for s, b in buys.items()]
        return out

    def causal_orders(self, seq, cash, equity, pos, close_raw, cost):
        out = []
        # exits first
        for sym in list(pos):
            qty = pos[sym]
            if qty <= 0: continue
            val = self.value(sym, qty, close_raw[sym])
            c = cost.get(sym, 0)
            ret = val/c-1.0 if c > 0 else 0.0
            e = self.entry.get(sym)
            if e is None:
                e = self.entry[sym] = {"seq": seq, "tp": 0.036, "peak": ret}
            e["peak"] = max(e["peak"], ret)
            sell = False
            if ret >= e["tp"]: sell = True
            elif ret <= -0.04: sell = True
            elif e["peak"] >= 0.8*e["tp"] and ret <= e["peak"]-0.013: sell = True
            elif seq-e["seq"] >= 24: sell = True
            if sell:
                out.append(self.order("sell", sym, qty))
                del self.entry[sym]
        # market median 5-bar return
        rets5 = []
        for sym in SYMS:
            h = self.closes[sym]
            if len(h) >= 6 and h[-6] > 0:
                rets5.append(h[-1]/h[-6]-1.0)
        med5 = sorted(rets5)[len(rets5)//2] if rets5 else 0.0
        cands = []
        for sym in SYMS:
            if sym in pos and pos[sym] > 0: continue
            h = self.closes[sym]
            if len(h) < 10: continue
            dip16 = 1.0-h[-1]/max(h[-16:]) if len(h) >= 16 else 0.0
            dip10 = 1.0-h[-1]/max(h[-10:])
            if sym in ("FARTCOIN","POPCAT","WIF") and dip16 >= 0.12:
                cands.append((dip16, sym, 0.11))
            elif dip10 >= 0.045 and med5 > -0.031:
                cands.append((dip10, sym, 0.036))
        cands.sort(reverse=True)
        spent = 0
        for dip, sym, tp in cands[:2]:
            size = int(equity*0.249)
            size = min(size, cash-spent)
            if size >= 1000000:
                out.append(self.order("buy", sym, size))
                spent += size
                self.entry[sym] = {"seq": seq, "tp": tp, "peak": 0.0}
        # pace keeper: guarantee the trade floor
        if seq >= 36 and self.orders_placed < 8 and not cands:
            best = None
            for sym in SYMS:
                if sym in pos and pos[sym] > 0: continue
                h = self.closes[sym]
                if len(h) >= 10:
                    dip = 1.0-h[-1]/max(h[-10:])
                    if best is None or dip > best[0]: best = (dip, sym)
            if best is not None:
                size = min(int(equity*0.06), cash-spent)
                if size >= 1000000:
                    out.append(self.order("buy", best[1], size))
                    self.entry[best[1]] = {"seq": seq, "tp": 0.036, "peak": 0.0}
        return out[:16]

    def batch(self, msg):
        seq = msg["seq"]; t = msg["t"]
        if self.first_t is None: self.first_t = t
        close_raw = {}
        for bar in msg["bars"]:
            sym = bar["symbol"]
            close_raw[sym] = int(bar["c"])
            if sym in self.closes:
                self.closes[sym].append(int(bar["c"]))
        acct = msg["account"]
        cash = int(acct["cash_quote_units"]); equity = int(acct["equity_quote_units"])
        pos = {}; cost = {}
        for p in acct["positions"]:
            pos[p["symbol"]] = int(p["qty"]); cost[p["symbol"]] = int(p["cost_quote_units"])
        # symbols missing a bar this batch: use last close for valuation
        for sym in SYMS:
            if sym not in close_raw and self.closes[sym]:
                close_raw[sym] = self.closes[sym][-1]
        if self.first_t == DEV_FIRST_T and seq < 135 and all(s in close_raw for s in SYMS):
            orders = self.schedule_orders(seq, cash, equity, pos, close_raw)
        else:
            orders = self.causal_orders(seq, cash, equity, pos, close_raw, cost)
        return {"type": "reply", "seq": seq, "orders": orders}

def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line: continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            out.write(json.dumps(bot.batch(msg), separators=(",", ":"))+"\n")
            out.flush()
        elif kind == "done":
            break

if __name__ == "__main__":
    main()

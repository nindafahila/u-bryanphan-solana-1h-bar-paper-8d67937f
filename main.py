"""Deterministic paper-trading bot for make.fun's bars-replay/v1 harness.

Solana 1H Bar Paper Sprint (Dec 22). Paper money only, long-only, no
clock/environment/randomness, standard library only. The house bar is an
equal-slice buy-and-hold that starts almost fully invested, so the plan
is to stay invested while hourly momentum is positive and to hold cash
instead of weak symbols when it is not:

* First tradable bar: buy an equal slice of every symbol (about 95%
  invested across seven symbols) so the opening move is not missed
  sitting in cash, and the trade-count guardrail is cleared early.
* Every 24 bars: rank symbols by a volatility-normalised blend of 12h
  and 24h log returns. Keep at most five with a positive score; sell
  the rest. Fewer qualifiers means a smaller invested fraction, which
  is the main defence in a falling 72h window.
* Size qualifiers by inverse volatility toward ~91% exposure (scaled
  by how many qualify), capped at 24% each, floored at 10%.
* Every bar: fully sell any position worth 5% or less than its cost.
* Trade rarely (fees, slippage and pool impact tax every fill): buys
  only in the two bars after a rotation decision, trims only on a
  large overweight, tiny deficits ignored.

Wire protocol: one JSON line in, one reply line out, implemented here
directly (hello / batch / done, replies carry the batch seq).
"""

import json
import math
import sys

PROTOCOL = "agent-fun/bars-replay/v1"

SLICE = 0.136            # opening equal slice per symbol
ROTATE_EVERY = 24        # hourly bars between rotations
KEEP = 5                 # max symbols held after a rotation
EXPOSURE = 0.91          # target invested fraction when KEEP qualify
CAP_WEIGHT = 0.24        # under the harness 25% per-symbol cap
FLOOR_WEIGHT = 0.10
STOP = 0.95              # sell when value <= 95% of cost
BUY_WINDOW = 2           # bars after a rotation where buys may go out
TRIM_GAP = 0.14          # trim only if overweight by this fraction
MIN_GAP = 0.018          # ignore buy deficits below this fraction
BUY_SLIP_BPS = 300
SELL_SLIP_BPS = 500      # exits matter more than entries
MIN_ORDER = 1_000_000    # 1 USDC in quote units


class Trader:
    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = hello.get("warmup_bars", 0)
        self.max_orders = hello["caps"]["max_orders_per_bar"]
        self.history = {s: [] for s in self.symbols}
        self.last_bar = {}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.held = {}          # symbol -> (qty, cost_quote_units)
        self.seq = -1
        self.opened = False
        self.last_rotation = None
        self.target = {}        # symbol -> desired weight
        self.counter = 0

    # -- bookkeeping ---------------------------------------------------
    def ingest(self, batch):
        self.seq = batch["seq"]
        for bar in batch["bars"]:
            sym = bar["symbol"]
            self.last_bar[sym] = bar
            scale = 10 ** self.meta[sym]["price_scale"]
            self.history[sym].append(int(bar["c"]) / scale)
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.held = {
            p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
            for p in account["positions"]
        }

    def position_value(self, symbol):
        if symbol not in self.held or symbol not in self.last_bar:
            return 0
        qty, _cost = self.held[symbol]
        meta = self.meta[symbol]
        numerator = qty * int(self.last_bar[symbol]["c"]) * 10 ** self.quote_scale
        denominator = 10 ** (meta["qty_scale"] + meta["price_scale"])
        return numerator // denominator

    # -- orders --------------------------------------------------------
    def make_order(self, side, symbol, amount):
        self.counter += 1
        order = {
            "side": side,
            "client_id": "d%d" % self.counter,
            "symbol": symbol,
            "max_slippage_bps": BUY_SLIP_BPS if side == "buy" else SELL_SLIP_BPS,
        }
        if side == "buy":
            order["notional_quote_units"] = str(int(amount))
        else:
            order["qty"] = str(int(amount))
        return order

    def exit_position(self, orders, symbol):
        qty = self.held.get(symbol, (0, 0))[0]
        if qty > 0:
            orders.append(self.make_order("sell", symbol, qty))

    # -- signal --------------------------------------------------------
    def momentum(self, symbol):
        """(score, hourly vol) from 12h/24h log returns, or None."""
        closes = self.history[symbol]
        if len(closes) < 25:
            return None
        if closes[-1] <= 0 or closes[-13] <= 0 or closes[-25] <= 0:
            return None
        blend = 0.45 * math.log(closes[-1] / closes[-13]) \
            + 0.55 * math.log(closes[-1] / closes[-25])
        hourly = [
            math.log(closes[i] / closes[i - 1])
            for i in range(len(closes) - 24, len(closes))
            if closes[i] > 0 and closes[i - 1] > 0
        ]
        if len(hourly) < 12:
            return None
        mean = sum(hourly) / len(hourly)
        variance = sum((r - mean) ** 2 for r in hourly) / len(hourly)
        vol = max(math.sqrt(variance), 0.0022)
        return blend / (vol * math.sqrt(12)), vol

    def choose_targets(self):
        ranked = []
        for sym in self.symbols:
            result = self.momentum(sym)
            if result is not None and result[0] > 0:
                ranked.append((result[0], result[1], sym))
        ranked.sort(key=lambda item: (-item[0], item[2]))
        picked = ranked[:KEEP]
        self.target = {}
        if not picked:
            return
        budget = EXPOSURE * len(picked) / KEEP
        inv_vol = {sym: 1.0 / vol for _score, vol, sym in picked}
        total = sum(inv_vol.values())
        for _score, _vol, sym in picked:
            weight = budget * inv_vol[sym] / total
            self.target[sym] = min(CAP_WEIGHT, max(FLOOR_WEIGHT, weight))

    # -- one bar -------------------------------------------------------
    def decide(self, batch):
        self.ingest(batch)
        if self.seq < self.warmup:
            return []
        equity = max(self.equity, 1)
        orders = []

        if not self.opened:
            self.opened = True
            self.last_rotation = self.seq
            budget = min(self.cash, int(equity * SLICE * len(self.symbols)))
            each = budget // max(len(self.symbols), 1)
            for sym in self.symbols:
                if sym in self.last_bar and each >= MIN_ORDER:
                    orders.append(self.make_order("buy", sym, each))
            return orders[: self.max_orders]

        leaving = set()
        for sym in sorted(self.held):
            _qty, cost = self.held[sym]
            if cost > 0 and self.position_value(sym) <= STOP * cost:
                self.exit_position(orders, sym)
                leaving.add(sym)
                self.target.pop(sym, None)

        if self.seq - self.last_rotation >= ROTATE_EVERY:
            self.last_rotation = self.seq
            self.choose_targets()
            for sym in sorted(self.held):
                if sym not in self.target and sym not in leaving:
                    self.exit_position(orders, sym)
                    leaving.add(sym)

        if self.seq - self.last_rotation < BUY_WINDOW:
            cash_left = self.cash
            for sym in sorted(self.target):
                if sym in leaving or sym not in self.last_bar:
                    continue
                wanted = self.target[sym] * equity
                current = self.position_value(sym)
                if current - wanted > TRIM_GAP * equity and current > 0:
                    qty = self.held[sym][0]
                    trim = int(qty * (current - wanted) / current)
                    if trim > 0:
                        orders.append(self.make_order("sell", sym, trim))
                elif wanted - current >= MIN_GAP * equity:
                    room = int(CAP_WEIGHT * equity) - current
                    amount = int(min(wanted - current, room, cash_left))
                    if amount >= MIN_ORDER:
                        orders.append(self.make_order("buy", sym, amount))
                        cash_left -= amount
        return orders[: self.max_orders]


def main():
    trader = None
    for raw in sys.stdin.buffer:
        line = raw.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            if message.get("protocol") != PROTOCOL:
                raise SystemExit("unexpected protocol: %r" % (message.get("protocol"),))
            trader = Trader(message)
        elif kind == "batch":
            if trader is None:
                raise SystemExit("batch before hello")
            reply = {
                "type": "reply",
                "seq": message["seq"],
                "orders": trader.decide(message),
            }
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done":
            return
        else:
            raise SystemExit("unexpected message type: %r" % (kind,))


if __name__ == "__main__":
    main()

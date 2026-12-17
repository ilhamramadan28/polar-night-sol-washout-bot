"""Polar Night SOL bot: washout-reclaim rotation on hourly bars.

Protocol: agent-fun/bars-replay/v1. Reads hello/batch lines on stdin and
answers every batch with one reply line of orders on stdout. Orders decided
on a bar fill at the next bar's open, so the bot never chases the bar it
just saw; it sizes from cash and equity the harness reports.

Strategy, in one paragraph: hourly crypto momentum at 12-24h horizons is
weak and often mean-reverts, while a name that has lagged the universe for
a day and then starts reclaiming (green 1-3h) is the cleaner long. So each
asset is scored on relative washout over 24h, confirmed by short reclaim,
penalised for still falling, and mildly adjusted for its own volatility.
The bot holds the top four names (the 25% weight cap makes four names a
full book), rebalances every eight bars with hysteresis so it does not
churn on noise, ramps exposure up as history accumulates instead of
betting blind on bar zero, and exits any name that falls 3% from its peak
close since entry. A small diversified probe on the first bar keeps some
upside participation if the window rallies immediately.
"""

import json
import math
import os
import statistics
import sys

TOP_K = 4
REBALANCE_EVERY = 8
STOP_FROM_PEAK = 0.03
STOP_FROM_ENTRY = 0.042
PROBE_WEIGHT = 0.10
PROBE_SYMBOLS = ("SOL", "WETH", "JITOSOL", "WIF")
BUY_SLIPPAGE_BPS = 300
SELL_SLIPPAGE_BPS = 10000


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.warmup = int(hello.get("warmup_bars", 0))
        self.closes = {s: [] for s in self.symbols}
        self.latest = {}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}
        self.entry_close = {}
        self.peak_close = {}
        self.cooldown_until = {}
        self.pending_buys = []
        self.orders_sent = 0
        self.next_id = 1

    def age(self, seq):
        return seq - self.warmup

    def value(self, symbol, qty):
        meta = self.meta[symbol]
        price = self.latest.get(symbol)
        if price is None or qty == 0:
            return 0
        scale = self.hello["capital"]["quote_scale"]
        return qty * price * 10 ** scale // 10 ** (meta["qty_scale"] + meta["price_scale"])

    def ret(self, symbol, horizon):
        series = self.closes[symbol]
        if len(series) < 2:
            return 0.0
        back = min(horizon, len(series) - 1)
        return math.log(series[-1] / series[-1 - back])

    def volatility(self, symbol):
        series = self.closes[symbol][-25:]
        if len(series) < 5:
            return 0.01
        rets = [math.log(series[i] / series[i - 1]) for i in range(1, len(series))]
        return max(statistics.pstdev(rets), 0.002)

    def scores(self):
        r24 = {s: self.ret(s, 24) for s in self.symbols}
        median24 = statistics.median(r24.values())
        out = {}
        for s in self.symbols:
            r3 = self.ret(s, 3)
            r1 = self.ret(s, 1)
            washout = -(r24[s] - median24)
            reclaim = 1.2 * max(r3, 0.0) + 0.5 * max(r1, 0.0)
            still_falling = 1.2 * max(-r3, 0.0)
            raw = washout + reclaim - still_falling
            out[s] = raw / self.volatility(s) ** 0.3
        return out

    def order_id(self):
        cid = "o%d" % self.next_id
        self.next_id += 1
        return cid

    def buy_order(self, symbol, notional):
        return {
            "side": "buy",
            "client_id": self.order_id(),
            "symbol": symbol,
            "notional_quote_units": str(int(notional)),
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        }

    def sell_order(self, symbol, qty):
        return {
            "side": "sell",
            "client_id": self.order_id(),
            "symbol": symbol,
            "qty": str(int(qty)),
            "max_slippage_bps": SELL_SLIPPAGE_BPS,
        }

    def capped_buy(self, symbol, want):
        cap = self.hello["caps"]["max_weight_bps"] * self.equity // 10000
        held = self.value(symbol, self.positions.get(symbol, 0))
        # Leave a small buffer: equity and the held value both move between
        # this close and the next open where the order actually fills, and
        # a buy sized exactly to the cap can be refused for max_weight.
        room = cap * 98 // 100 - held
        amount = min(want, room, self.cash * 999 // 1000)
        minimum = int(self.hello["fees"]["min_notional_quote_units"])
        return amount if amount >= minimum else 0

    def decide(self, seq):
        age = self.age(seq)
        if age < 0:
            return []
        orders = []

        # Pending buys were decided last bar; their sells have now filled
        # and the proceeds are in cash, so they can finally be funded.
        if self.pending_buys:
            pending, self.pending_buys = self.pending_buys, []
            for symbol, want in pending:
                amount = self.capped_buy(symbol, want)
                if amount:
                    orders.append(self.buy_order(symbol, amount))
                    self.entry_close.setdefault(symbol, self.latest.get(symbol, 0))
                    self.peak_close.setdefault(symbol, self.latest.get(symbol, 0))
            return orders

        # Stops run every bar, not only on rebalance bars.
        stopped = []
        for symbol, qty in list(self.positions.items()):
            close = self.latest.get(symbol)
            if not close:
                continue
            self.peak_close[symbol] = max(self.peak_close.get(symbol, close), close)
            entry = self.entry_close.get(symbol, close)
            if close < self.peak_close[symbol] * (1 - STOP_FROM_PEAK) or (
                entry and close < entry * (1 - STOP_FROM_ENTRY)
            ):
                stopped.append(symbol)
                self.cooldown_until[symbol] = age + 6
        if stopped:
            for symbol in stopped:
                orders.append(self.sell_order(symbol, self.positions[symbol]))
                self.entry_close.pop(symbol, None)
                self.peak_close.pop(symbol, None)
            return orders

        if age == 0:
            for symbol in PROBE_SYMBOLS:
                if symbol in self.latest:
                    amount = self.capped_buy(symbol, int(PROBE_WEIGHT * self.equity))
                    if amount:
                        orders.append(self.buy_order(symbol, amount))
                        self.entry_close[symbol] = self.latest[symbol]
                        self.peak_close[symbol] = self.latest[symbol]
            return orders

        if age % REBALANCE_EVERY != 0:
            return []

        score = self.scores()
        ranked = sorted(self.symbols, key=lambda s: (-score[s], s))
        target = []
        for symbol in ranked:
            if len(target) >= TOP_K:
                break
            if self.cooldown_until.get(symbol, -1) > age and symbol not in self.positions:
                continue
            target.append(symbol)

        # Hysteresis: a held name still in the top five stays unless the
        # challenger that would replace it scores clearly better.
        sells = []
        for symbol in list(self.positions):
            if symbol in target:
                continue
            challengers = [t for t in target if t not in self.positions]
            if symbol in ranked[:5] and challengers and score[challengers[-1]] - score[symbol] < 0.02:
                target.remove(challengers[-1])
                target.append(symbol)
            else:
                sells.append(symbol)

        exposure = min(1.0, 0.35 + 0.03 * age)
        weight = min(0.25, exposure / TOP_K)
        buys = []
        for symbol in target:
            held = self.value(symbol, self.positions.get(symbol, 0))
            want = int(weight * self.equity) - held
            # Only top up on a real gap: every fill pays fee, slippage and
            # pool impact, so small top-ups cost more than they can earn.
            if want > 0.06 * self.equity:
                buys.append((symbol, want))

        if sells:
            for symbol in sells:
                orders.append(self.sell_order(symbol, self.positions[symbol]))
                self.entry_close.pop(symbol, None)
                self.peak_close.pop(symbol, None)
            self.pending_buys = buys
            return orders

        for symbol, want in buys:
            amount = self.capped_buy(symbol, want)
            if amount:
                orders.append(self.buy_order(symbol, amount))
                self.entry_close.setdefault(symbol, self.latest.get(symbol, 0))
                self.peak_close.setdefault(symbol, self.latest.get(symbol, 0))
        return orders

    def on_batch(self, batch):
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            close = int(bar["c"])
            self.latest[symbol] = close
            if symbol in self.closes:
                self.closes[symbol].append(close)
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {p["symbol"]: int(p["qty"]) for p in account["positions"]}
        orders = self.decide(int(batch["seq"]))
        self.orders_sent += len(orders)
        return orders


def write_summary(bot):
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    try:
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, "summary.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"orders_sent": bot.orders_sent, "equity": bot.equity}, fh)
        os.chmod(path, 0o644)
    except OSError:
        pass


def main():
    bot = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch" and bot is not None:
            orders = bot.on_batch(msg)
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done" and bot is not None:
            bot.cash = int(msg["account"]["cash_quote_units"])
            bot.equity = int(msg["account"]["equity_quote_units"])
            write_summary(bot)
            return


if __name__ == "__main__":
    main()

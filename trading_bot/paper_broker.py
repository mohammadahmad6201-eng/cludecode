"""A pretend broker. It tracks cash and positions in a JSON file and never
touches a real exchange account, so no real money can be lost.

It can hold one position at a time, either:
  * LONG  - we bought coins; we profit if the price goes UP
  * SHORT - we borrowed coins and sold them; we profit if the price goes DOWN

Trade log "side" values:
  BUY   = open a long      SELL  = close a long
  SHORT = open a short     COVER = close a short
"""

import csv
import json
import os
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone

from .config import Settings

OPEN_SIDE = {"long": "BUY", "short": "SHORT"}
CLOSE_SIDE = {"long": "SELL", "short": "COVER"}


@dataclass
class Account:
    cash: float
    side: str = ""             # "", "long" or "short"
    coins: float = 0.0         # position size in coins
    entry_price: float = 0.0
    cost_basis: float = 0.0    # dollars put into the position, entry fee included
    funding: float = 0.0       # short borrowing fees paid on the current position
    total_funding: float = 0.0  # all borrowing fees ever paid
    wait_for_flip: str = ""    # after a stop-loss, don't re-enter this side until the bias flips
    stop: float = 0.0          # explicit stop-loss price for this trade (0 = use stop_loss_pct)
    target: float = 0.0        # explicit take-profit price (0 = use take_profit_pct)
    breakeven_at: float = 0.0  # when price touches this, move the stop to the entry (0 = off)

    def position_value(self, price: float) -> float:
        """What the position is worth right now (before the exit fee)."""
        if not self.side:
            return 0.0
        if self.side == "long":
            return self.coins * price
        # short: our collateral plus (entry - price) per coin
        return max(0.0, self.coins * (2 * self.entry_price - price))

    def unrealized_pnl(self, price: float) -> float:
        return self.position_value(price) - self.cost_basis - self.funding if self.side else 0.0

    def equity(self, price: float) -> float:
        return self.cash + self.position_value(price)


class PaperBroker:
    def __init__(self, s: Settings, persist: bool = True):
        self.s = s
        self.persist = persist
        self.trades: list[dict] = []
        self.account = self._load() if persist else Account(cash=s.starting_cash)

    # --- trading -------------------------------------------------------
    def open(self, side: str, price: float, when: int, reason: str,
             notional: float | None = None, stop: float = 0.0, target: float = 0.0,
             breakeven_at: float = 0.0) -> dict | None:
        a = self.account
        if a.side or side not in ("long", "short"):
            return None
        if notional is not None:
            # Explicit size (scalping): may be larger than the cash when the
            # strategy allows leverage; the cash then goes negative (borrowed).
            if a.equity(price) <= 0:
                return None  # account wiped out
            spend = notional
        else:
            spend = min(a.equity(price) * self.s.position_size_pct, a.cash)
        if spend <= 1:
            return None
        fee = spend * self.s.fee_pct
        a.cash -= spend
        a.side, a.coins, a.entry_price = side, (spend - fee) / price, price
        a.cost_basis, a.funding, a.wait_for_flip = spend, 0.0, ""
        a.stop, a.target, a.breakeven_at = stop, target, breakeven_at
        return self._record(OPEN_SIDE[side], price, a.coins, fee, when, reason)

    def close(self, price: float, when: int, reason: str) -> dict | None:
        a = self.account
        if not a.side:
            return None
        side, coins = a.side, a.coins
        value = a.position_value(price)
        fee = coins * price * self.s.fee_pct
        # Profit = what we got back minus everything we paid: both fees and
        # (for shorts) the borrowing fees.
        pnl = (value - fee) - a.cost_basis - a.funding
        a.cash += value - fee
        a.side, a.coins, a.entry_price, a.cost_basis, a.funding = "", 0.0, 0.0, 0.0, 0.0
        a.stop, a.target, a.breakeven_at = 0.0, 0.0, 0.0
        return self._record(CLOSE_SIDE[side], price, coins, fee, when, reason, pnl)

    def charge_funding(self, price: float, days: float) -> float:
        """Shorts pay a small daily fee to borrow the coins."""
        a = self.account
        if a.side != "short" or self.s.short_fee_pct_per_day <= 0:
            return 0.0
        cost = a.coins * price * self.s.short_fee_pct_per_day * days
        a.cash -= cost
        a.funding += cost
        a.total_funding += cost
        if self.persist:
            self._save()
        return cost

    def check_stops(self, candle_low: float, candle_high: float, candle_open: float,
                    when: int) -> dict | None:
        """Exit if the stop-loss or take-profit level was touched during the candle.

        Uses the candle's low/high (not just its close), because a real stop
        order triggers the moment the price touches it. If the candle OPENED
        past the level (a price gap), we fill at the open, which is worse.
        If both levels were touched in one candle we assume the stop-loss
        came first (the pessimistic choice).
        """
        a, s = self.account, self.s
        if not a.side:
            return None
        sl, tp = s.stop_loss_pct, s.take_profit_pct
        if a.side == "long":
            stop = a.stop or a.entry_price * (1 - sl)
            target = a.target or a.entry_price * (1 + tp)
            has_stop, has_target = bool(a.stop) or sl > 0, bool(a.target) or tp > 0
            stop_hit, target_hit = has_stop and candle_low <= stop, has_target and candle_high >= target
            stop_fill, target_fill = min(stop, candle_open), max(target, candle_open)
        else:
            stop = a.stop or a.entry_price * (1 + sl)
            target = a.target or a.entry_price * (1 - tp)
            has_stop, has_target = bool(a.stop) or sl > 0, bool(a.target) or tp > 0
            stop_hit, target_hit = has_stop and candle_high >= stop, has_target and candle_low <= target
            stop_fill, target_fill = max(stop, candle_open), min(target, candle_open)

        side = a.side
        if stop_hit:
            why = f"Stop-loss hit at {stop:,.2f}" if a.stop else f"Stop-loss hit ({sl:.0%} against the {side})"
            trade = self.close(stop_fill, when, why)
            a.wait_for_flip = side if s.wait_for_flip_after_stop else ""
            if self.persist:
                self._save()
            return trade
        if target_hit:
            why = f"Take-profit hit at {target:,.2f}" if a.target else f"Take-profit hit ({tp:.0%} in favour of the {side})"
            return self.close(target_fill, when, why)
        # Break-even: once price touches the trigger, the stop moves to the
        # entry (from the next candle on, since we can't see the order of
        # moves inside one candle).
        if a.breakeven_at:
            touched = candle_low <= a.breakeven_at if side == "short" else candle_high >= a.breakeven_at
            if touched:
                a.stop, a.breakeven_at = a.entry_price, 0.0
                if self.persist:
                    self._save()
        return None

    def stop_price(self) -> float | None:
        a = self.account
        if a.side and a.stop:
            return a.stop
        if not a.side or self.s.stop_loss_pct <= 0:
            return None
        return a.entry_price * (1 - self.s.stop_loss_pct if a.side == "long" else 1 + self.s.stop_loss_pct)

    # --- bookkeeping ---------------------------------------------------
    def _record(self, side, price, coins, fee, when, reason, pnl=None) -> dict:
        trade = {
            "ts": int(when),
            "time": datetime.fromtimestamp(when, timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "side": side,
            "price": round(price, 2),
            "coins": round(coins, 8),
            "fee": round(fee, 2),
            "pnl": None if pnl is None else round(pnl, 2),
            "cash_after": round(self.account.cash, 2),
            "reason": reason,
        }
        self.trades.append(trade)
        if self.persist:
            self._save()
            self._append_log(trade)
        return trade

    def _load(self) -> Account:
        if os.path.exists(self.s.state_file):
            with open(self.s.state_file) as f:
                data = json.load(f)
            known = {f.name for f in fields(Account)}
            data = {k: v for k, v in data.items() if k in known}
            if data.get("coins", 0) > 0 and not data.get("side"):
                data["side"] = "long"  # account saved by the older long-only bot
            return Account(**data)
        return Account(cash=self.s.starting_cash)

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.s.state_file), exist_ok=True)
        with open(self.s.state_file, "w") as f:
            json.dump(asdict(self.account), f, indent=2)

    def _append_log(self, trade: dict) -> None:
        os.makedirs(os.path.dirname(self.s.trade_log_file), exist_ok=True)
        new_file = not os.path.exists(self.s.trade_log_file)
        with open(self.s.trade_log_file, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(trade))
            if new_file:
                w.writeheader()
            w.writerow(trade)

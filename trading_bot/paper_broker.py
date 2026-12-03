"""A pretend broker. It tracks cash and coins in a JSON file and never
touches a real exchange account, so no real money can be lost."""

import csv
import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from .config import Settings


@dataclass
class Account:
    cash: float
    coins: float = 0.0
    entry_price: float = 0.0   # average price we bought at (0 = no position)

    def equity(self, price: float) -> float:
        return self.cash + self.coins * price


class PaperBroker:
    def __init__(self, s: Settings, persist: bool = True):
        self.s = s
        self.persist = persist
        self.trades: list[dict] = []
        self.account = self._load() if persist else Account(cash=s.starting_cash)

    # --- trading -------------------------------------------------------
    def buy(self, price: float, when: int, reason: str) -> dict | None:
        if self.account.coins > 0:
            return None  # already holding; keep it simple: one position at a time
        spend = self.account.equity(price) * self.s.position_size_pct
        spend = min(spend, self.account.cash)
        if spend <= 1:
            return None
        fee = spend * self.s.fee_pct
        coins = (spend - fee) / price
        self.account.cash -= spend
        self.account.coins = coins
        self.account.entry_price = price
        return self._record("BUY", price, coins, fee, when, reason)

    def sell(self, price: float, when: int, reason: str) -> dict | None:
        if self.account.coins <= 0:
            return None
        coins = self.account.coins
        proceeds = coins * price
        fee = proceeds * self.s.fee_pct
        pnl = (price - self.account.entry_price) * coins - fee
        self.account.cash += proceeds - fee
        self.account.coins = 0.0
        self.account.entry_price = 0.0
        return self._record("SELL", price, coins, fee, when, reason, pnl)

    def check_stops(self, price: float, when: int) -> dict | None:
        """Exit automatically if the stop-loss or take-profit level is hit."""
        a = self.account
        if a.coins <= 0:
            return None
        if price <= a.entry_price * (1 - self.s.stop_loss_pct):
            return self.sell(price, when, f"Stop-loss hit ({self.s.stop_loss_pct:.0%} below entry)")
        if price >= a.entry_price * (1 + self.s.take_profit_pct):
            return self.sell(price, when, f"Take-profit hit ({self.s.take_profit_pct:.0%} above entry)")
        return None

    # --- bookkeeping ---------------------------------------------------
    def _record(self, side, price, coins, fee, when, reason, pnl=None) -> dict:
        trade = {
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
                return Account(**json.load(f))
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

# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 haoc

"""
回测引擎：精确价格成交（高低价区间判断）+ 复利模式
"""

import pandas as pd
import numpy as np
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Callable


@dataclass
class Position:
    code: str
    entry_date: pd.Timestamp
    entry_price: float
    shares: int
    cost: float          # 含手续费总成本
    hold_days: int = 0
    extended: bool = False   # 是否已进入延长持有期（跳过止损）
    ref_high: float = 0.0
    ref_high_date: str = ""
    position_pct_used: float = 0.0   # 买入时实际仓位占总资产比例


@dataclass
class Trade:
    code: str
    entry_date: pd.Timestamp
    exit_date: pd.Timestamp
    entry_price: float
    exit_price: float
    shares: int
    pnl: float
    pnl_pct: float
    exit_reason: str     # "take_profit" | "stop_loss" | "max_hold_days" | "end_of_backtest"
    cost: float = 0.0    # 买入总成本（含手续费），模拟模式用于计算总投入
    ref_high: float = 0.0        # 触发买入时的参考最高价
    ref_high_date: str = ""      # 参考最高价对应日期
    position_pct_used: float = 0.0   # 买入时实际仓位占总资产比例


class BacktestEngine:

    def __init__(self, config: dict, initial_capital: float = 100000.0,
                 progress_cb: Optional[Callable] = None):
        self.config = config
        self.initial_capital = initial_capital
        self.progress_cb = progress_cb  # 进度回调 fn(current, total, msg)

    def run(self, stock_signals: Dict[str, pd.DataFrame]) -> dict:
        """
        stock_signals: {code: df}
        df 必须含列：date, open, high, low, close, signal, trigger_price
        """
        if self.config.get("sim_mode"):
            return self._run_sim(stock_signals)
        return self._run_normal(stock_signals)

    def _run_sim(self, stock_signals: Dict[str, pd.DataFrame]) -> dict:
        """模拟模式：每笔固定金额，所有信号强制成交，不受资金限制。"""
        cfg = self.config
        commission = cfg.get("commission", 0.001)
        take_profit_pct = cfg.get("take_profit", 0.20)
        stop_loss_pct = cfg.get("stop_loss", 0.10)
        max_hold_days = cfg.get("max_hold_days", 5)
        extend_hold_days = cfg.get("extend_hold_days", 0)
        total_hold_days = max_hold_days + extend_hold_days
        sim_amount = cfg.get("sim_amount", 1_000_000)   # 每笔买入金额（元）

        all_dates = sorted(set(
            date for df in stock_signals.values() for date in df["date"]
        ))
        lookup: Dict[str, Dict] = {}
        for code, df in stock_signals.items():
            lookup[code] = {row["date"]: row for _, row in df.iterrows()}

        positions: List[Position] = []
        trades: List[Trade] = []
        total_dates = len(all_dates)

        for idx, date in enumerate(all_dates):
            if self.progress_cb and idx % 10 == 0:
                self.progress_cb(idx, total_dates, f"回测中 {date.date()}")

            is_last_date = (idx == total_dates - 1)

            # --- 卖出 ---
            still_holding = []
            for pos in positions:
                row = lookup[pos.code].get(date)
                if row is None:
                    still_holding.append(pos)
                    continue

                pos.hold_days += 1
                high, low, close = row["high"], row["low"], row["close"]
                tp_price = pos.entry_price * (1 + take_profit_pct)
                sl_price = pos.entry_price * (1 - stop_loss_pct)

                exit_price = exit_reason = None

                if high >= tp_price and low <= tp_price <= high:
                    exit_price, exit_reason = tp_price, "take_profit"
                elif low <= sl_price and low <= sl_price <= high:
                    if extend_hold_days > 0 and not pos.extended and pos.hold_days < max_hold_days:
                        pos.extended = True
                    else:
                        exit_price, exit_reason = sl_price, "stop_loss"
                elif pos.hold_days >= (total_hold_days if pos.extended else max_hold_days):
                    exit_price, exit_reason = close, "max_hold_days"

                if exit_price is not None:
                    proceeds = exit_price * pos.shares * (1 - commission)
                    pnl = proceeds - pos.cost
                    trades.append(Trade(
                        code=pos.code, entry_date=pos.entry_date, exit_date=date,
                        entry_price=pos.entry_price, exit_price=exit_price,
                        shares=pos.shares, pnl=pnl, pnl_pct=pnl / pos.cost,
                        exit_reason=exit_reason, cost=pos.cost,
                        ref_high=pos.ref_high, ref_high_date=pos.ref_high_date,
                    ))
                else:
                    still_holding.append(pos)
            positions = still_holding

            # --- 买入（模拟模式：所有信号强制成交，同一股票不重复持仓）---
            if not is_last_date:
                held_codes = {p.code for p in positions}
                sold_today = {t.code for t in trades if t.exit_date == date}
                used_ref = {(t.code, t.ref_high, t.ref_high_date) for t in trades}
                buy_candidates = []
                for code in lookup:
                    if code in held_codes or code in sold_today:
                        continue
                    row = lookup[code].get(date)
                    if row is None or row.get("signal", 0) != 1:
                        continue
                    tp = row.get("trigger_price")
                    if not tp or pd.isna(tp):
                        continue
                    ref_high = float(row.get("ref_high", 0) or 0)
                    ref_high_date = str(row.get("ref_high_date", "") or "")
                    if (code, ref_high, ref_high_date) in used_ref:
                        continue
                    buy_candidates.append((code, float(tp), row.get("market_cap", 0) or 0, ref_high, ref_high_date))

                buy_candidates.sort(key=lambda x: x[2], reverse=(cfg.get("cap_sort_order", "desc") == "desc"))
                for code, trigger_price, _, ref_high, ref_high_date in buy_candidates:
                    lot = 200 if code.startswith("sh.688") else 100
                    shares = int(sim_amount / trigger_price / lot) * lot
                    if shares <= 0:
                        continue
                    cost = trigger_price * shares * (1 + commission)
                    positions.append(Position(
                        code=code, entry_date=date, entry_price=trigger_price,
                        shares=shares, cost=cost,
                        ref_high=ref_high, ref_high_date=ref_high_date,
                    ))

        # 强制平仓
        last_date = all_dates[-1] if all_dates else None
        for pos in positions:
            row = lookup[pos.code].get(last_date)
            exit_price = row["close"] if row is not None else pos.entry_price
            proceeds = exit_price * pos.shares * (1 - commission)
            pnl = proceeds - pos.cost
            trades.append(Trade(
                code=pos.code, entry_date=pos.entry_date, exit_date=last_date,
                entry_price=pos.entry_price, exit_price=exit_price,
                shares=pos.shares, pnl=pnl, pnl_pct=pnl / pos.cost,
                exit_reason="end_of_backtest", cost=pos.cost,
                ref_high=pos.ref_high, ref_high_date=pos.ref_high_date,
            ))

        trades_df = pd.DataFrame([t.__dict__ for t in trades]) if trades else pd.DataFrame()

        total_cost = trades_df["cost"].sum() if not trades_df.empty else 0
        total_pnl  = trades_df["pnl"].sum()  if not trades_df.empty else 0
        total_return = total_pnl / total_cost if total_cost > 0 else 0

        if not trades_df.empty:
            win = trades_df[trades_df["pnl"] > 0]
            loss = trades_df[trades_df["pnl"] <= 0]
            win_rate = len(win) / len(trades_df)
            avg_win  = win["pnl_pct"].mean()  if not win.empty  else 0.0
            avg_loss = loss["pnl_pct"].mean() if not loss.empty else 0.0
            profit_factor = (
                win["pnl"].sum() / abs(loss["pnl"].sum())
                if not loss.empty and loss["pnl"].sum() != 0 else float("inf")
            )
            exit_counts = trades_df["exit_reason"].value_counts().to_dict()
        else:
            win_rate = avg_win = avg_loss = profit_factor = 0.0
            exit_counts = {}

        trades_records = []
        for t in trades:
            trades_records.append({
                "code": t.code,
                "entry_date": str(t.entry_date.date()) if hasattr(t.entry_date, "date") else str(t.entry_date),
                "exit_date":  str(t.exit_date.date())  if hasattr(t.exit_date,  "date") else str(t.exit_date),
                "entry_price": round(t.entry_price, 3),
                "exit_price":  round(t.exit_price,  3),
                "shares": t.shares,
                "pnl":     round(t.pnl, 2),
                "pnl_pct": round(t.pnl_pct, 4),
                "exit_reason": t.exit_reason,
                "ref_high": t.ref_high,
                "ref_high_date": t.ref_high_date,
            })

        return {
            "sim_mode": True,
            "sim_amount": sim_amount,
            "summary": {
                "total_cost":    round(total_cost, 2),
                "total_pnl":     round(total_pnl, 2),
                "total_return":  round(total_return, 4),
                "total_trades":  len(trades_df),
                "win_rate":      round(win_rate, 4),
                "avg_win":       round(avg_win, 4),
                "avg_loss":      round(avg_loss, 4),
                "profit_factor": round(profit_factor, 3) if profit_factor != float("inf") else 999,
                "exit_counts":   exit_counts,
            },
            "trades": trades_records,
            "equity_curve": [],
            "skipped_buys": [],
        }

    def _run_normal(self, stock_signals: Dict[str, pd.DataFrame]) -> dict:
        cfg = self.config
        commission = cfg.get("commission", 0.001)
        take_profit_pct = cfg.get("take_profit", 0.20)
        stop_loss_pct = cfg.get("stop_loss", 0.10)
        max_hold_days = cfg.get("max_hold_days", 5)
        extend_hold_days = cfg.get("extend_hold_days", 0)   # 延长持有天数
        cooldown_days = int(cfg.get("cooldown_days", 0))
        cooldown_loss_only = bool(cfg.get("cooldown_loss_only", True))
        pct_1_3 = cfg.get("position_pct_1_3", 0.30)
        pct_4   = cfg.get("position_pct_4",   0.25)
        pct_5   = cfg.get("position_pct_5",   0.20)
        pct_6p  = cfg.get("position_pct_6p",  0.15)
        total_hold_days = max_hold_days + extend_hold_days

        # 合并所有日期
        all_dates = sorted(set(
            date for df in stock_signals.values() for date in df["date"]
        ))

        # 构建快速查询：{code: {date: row_dict}}
        lookup: Dict[str, Dict] = {}
        for code, df in stock_signals.items():
            lookup[code] = {row["date"]: row for _, row in df.iterrows()}

        cash = self.initial_capital
        positions: List[Position] = []
        trades: List[Trade] = []
        skipped_buys: List[dict] = []
        equity_curve = []
        cooldown: Dict[str, pd.Timestamp] = {}  # code -> 最早可再买入日期
        date_index = {d: i for i, d in enumerate(all_dates)}  # 快速查日期索引
        total_dates = len(all_dates)

        for idx, date in enumerate(all_dates):
            if self.progress_cb and idx % 10 == 0:
                self.progress_cb(idx, total_dates, f"回测中 {date.date()}")

            is_last_date = (idx == total_dates - 1)

            # --- 卖出检查（优先止盈 > 止损 > 到期）---
            still_holding = []
            for pos in positions:
                row = lookup[pos.code].get(date)
                if row is None:
                    still_holding.append(pos)
                    continue

                pos.hold_days += 1
                high = row["high"]
                low = row["low"]
                close = row["close"]

                tp_price = pos.entry_price * (1 + take_profit_pct)
                sl_price = pos.entry_price * (1 - stop_loss_pct)

                exit_price = None
                exit_reason = None

                # 止盈：始终有效
                if high >= tp_price and low <= tp_price <= high:
                    exit_price = tp_price
                    exit_reason = "take_profit"
                # 止损：触发时若设置了延长期且尚未激活，则激活延长而不卖出
                elif low <= sl_price and low <= sl_price <= high:
                    if extend_hold_days > 0 and not pos.extended and pos.hold_days < max_hold_days:
                        pos.extended = True   # 激活延长，本次不卖出
                    else:
                        exit_price = sl_price
                        exit_reason = "stop_loss"
                # 到期：未激活延长时 max_hold_days 到期；激活后 total_hold_days 到期
                elif pos.hold_days >= (total_hold_days if pos.extended else max_hold_days):
                    exit_price = close
                    exit_reason = "max_hold_days"

                if exit_price is not None:
                    proceeds = exit_price * pos.shares * (1 - commission)
                    pnl = proceeds - pos.cost
                    pnl_pct = pnl / pos.cost
                    trades.append(Trade(
                        code=pos.code,
                        entry_date=pos.entry_date,
                        exit_date=date,
                        entry_price=pos.entry_price,
                        exit_price=exit_price,
                        shares=pos.shares,
                        pnl=pnl,
                        pnl_pct=pnl_pct,
                        exit_reason=exit_reason,
                        ref_high=pos.ref_high,
                        ref_high_date=pos.ref_high_date,
                        position_pct_used=pos.position_pct_used,
                    ))
                    cash += proceeds
                    # 冷静期：记录该股票最早可再买入的日期（按交易日索引）
                    if cooldown_days > 0:
                        apply_cd = (not cooldown_loss_only) or (pnl < 0)
                        if apply_cd:
                            date_idx = date_index[date]
                            resume_idx = min(date_idx + cooldown_days, len(all_dates) - 1)
                            cooldown[pos.code] = all_dates[resume_idx]
                else:
                    still_holding.append(pos)

            positions = still_holding

            # --- 买入检查（按市值从大到小排序，最后一天不买入）---
            held_codes = {p.code for p in positions}
            sold_today = {t.code for t in trades if t.exit_date == date}  # 当日已卖出的股票
            # 已用过的参考高点：同一股票+同一参考价+同一参考日期不重复买入
            used_ref = {(t.code, t.ref_high, t.ref_high_date) for t in trades}
            if not is_last_date:
                buy_candidates = []
                for code in lookup:
                    if code in held_codes or code in sold_today:
                        continue
                    if cooldown_days > 0 and code in cooldown and date < cooldown[code]:
                        continue
                    row = lookup[code].get(date)
                    if row is None or row.get("signal", 0) != 1:
                        continue
                    trigger_price = row.get("trigger_price")
                    if not trigger_price or pd.isna(trigger_price):
                        continue
                    ref_high = float(row.get("ref_high", 0) or 0)
                    ref_high_date = str(row.get("ref_high_date", "") or "")
                    if (code, ref_high, ref_high_date) in used_ref:
                        continue
                    market_cap = row.get("market_cap", 0) or 0
                    buy_candidates.append((code, trigger_price, market_cap, ref_high, ref_high_date))

                # 市值降序
                buy_candidates.sort(key=lambda x: x[2], reverse=(cfg.get("cap_sort_order", "desc") == "desc"))
                # 按当日触发数选择仓位比例
                n = len(buy_candidates)
                if n <= 3:
                    pct = pct_1_3
                elif n == 4:
                    pct = pct_4
                elif n == 5:
                    pct = pct_5
                else:
                    pct = pct_6p

                for i, (code, trigger_price, _, ref_high, ref_high_date) in enumerate(buy_candidates):
                    # 复利：用当前总资金计算仓位
                    current_total = cash + sum(
                        lookup[p.code][date]["close"] * p.shares
                        for p in positions if date in lookup[p.code]
                    )
                    alloc = current_total * pct
                    # 科创板(sh.688xxx)最小买入单位200股，其余100股
                    lot = 200 if code.startswith("sh.688") else 100
                    shares = int(alloc / trigger_price / lot) * lot
                    cost = trigger_price * shares * (1 + commission)

                    if cost > cash:
                        # 最后一笔：用剩余资金买满
                        if i == len(buy_candidates) - 1:
                            shares = int(cash / trigger_price / (1 + commission) / lot) * lot
                            cost = trigger_price * shares * (1 + commission)
                        if shares <= 0 or cost > cash:
                            skipped_buys.append({
                                "date": str(date.date()),
                                "code": code,
                                "trigger_price": round(float(trigger_price), 3),
                                "reason": "满仓不可买入",
                            })
                            continue
                    elif shares <= 0:
                        skipped_buys.append({
                            "date": str(date.date()),
                            "code": code,
                            "trigger_price": round(float(trigger_price), 3),
                            "reason": "满仓不可买入",
                        })
                        continue

                    actual_pct = cost / current_total if current_total > 0 else 0.0
                    cash -= cost
                    positions.append(Position(
                        code=code,
                        entry_date=date,
                        entry_price=trigger_price,
                        shares=shares,
                        cost=cost,
                        ref_high=ref_high,
                        ref_high_date=ref_high_date,
                        position_pct_used=actual_pct,
                    ))

            # --- 当日净值 ---
            holdings_value = sum(
                lookup[p.code][date]["close"] * p.shares
                for p in positions if date in lookup[p.code]
            )
            equity_curve.append({
                "date": date,
                "equity": cash + holdings_value,
                "cash": cash,
                "holdings": holdings_value,
                "position_count": len(positions),
            })

        # --- 回测结束强制平仓 ---
        last_date = all_dates[-1] if all_dates else None
        for pos in positions:
            row = lookup[pos.code].get(last_date)
            if row is None:
                continue
            exit_price = row["close"]
            proceeds = exit_price * pos.shares * (1 - commission)
            pnl = proceeds - pos.cost
            trades.append(Trade(
                code=pos.code,
                entry_date=pos.entry_date,
                exit_date=last_date,
                entry_price=pos.entry_price,
                exit_price=exit_price,
                shares=pos.shares,
                pnl=pnl,
                pnl_pct=pnl / pos.cost,
                exit_reason="end_of_backtest",
                ref_high=pos.ref_high,
                ref_high_date=pos.ref_high_date,
                position_pct_used=pos.position_pct_used,
            ))

        trades_df = pd.DataFrame([t.__dict__ for t in trades]) if trades else pd.DataFrame()
        equity_df = pd.DataFrame(equity_curve)
        summary = self._compute_summary(equity_df, trades_df)

        if self.progress_cb:
            self.progress_cb(total_dates, total_dates, "回测完成")

        return {"trades": trades_df, "equity_curve": equity_df, "summary": summary,
                "skipped_buys": skipped_buys}

    def _compute_summary(self, equity_df: pd.DataFrame, trades_df: pd.DataFrame) -> dict:
        if equity_df.empty:
            return {}

        equity = equity_df["equity"]
        total_return = (equity.iloc[-1] - self.initial_capital) / self.initial_capital
        n_days = len(equity_df)
        annual_return = (1 + total_return) ** (252 / max(n_days, 1)) - 1

        rolling_max = equity.cummax()
        drawdown = (equity - rolling_max) / rolling_max
        max_drawdown = drawdown.min()

        daily_returns = equity.pct_change().dropna()
        rf_daily = 0.03 / 252
        excess = daily_returns - rf_daily
        sharpe = (excess.mean() / excess.std() * np.sqrt(252)) if excess.std() > 0 else 0.0

        if not trades_df.empty:
            win = trades_df[trades_df["pnl"] > 0]
            loss = trades_df[trades_df["pnl"] <= 0]
            win_rate = len(win) / len(trades_df)
            avg_win = win["pnl_pct"].mean() if not win.empty else 0.0
            avg_loss = loss["pnl_pct"].mean() if not loss.empty else 0.0
            profit_factor = (
                win["pnl"].sum() / abs(loss["pnl"].sum())
                if not loss.empty and loss["pnl"].sum() != 0 else float("inf")
            )
            exit_counts = trades_df["exit_reason"].value_counts().to_dict()
        else:
            win_rate = avg_win = avg_loss = profit_factor = 0.0
            exit_counts = {}

        return {
            "initial_capital": self.initial_capital,
            "final_equity": round(float(equity.iloc[-1]), 2),
            "total_return": round(total_return, 4),
            "annual_return": round(annual_return, 4),
            "max_drawdown": round(float(max_drawdown), 4),
            "sharpe": round(sharpe, 3),
            "total_trades": len(trades_df),
            "win_rate": round(win_rate, 4),
            "avg_win": round(avg_win, 4),
            "avg_loss": round(avg_loss, 4),
            "profit_factor": round(profit_factor, 3) if profit_factor != float("inf") else 999,
            "exit_counts": exit_counts,
        }

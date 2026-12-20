# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 haoc

"""
策略1：短期回调买入
买入条件（AND 逻辑）：
  1. 在 swing_window 天内，从最高价（high）下跌 >= swing
  2. 触发价 p = rolling_max_high * (1 - swing)
     若当日 low <= p <= high，则当日以 p 成交
  3. 非 ST 股票
"""

import numpy as np
import pandas as pd

from .base import BaseStrategy


class Strategy1(BaseStrategy):

    @classmethod
    def default_params(cls) -> dict:
        return {
            "swing": 0.30,
            "swing_window": 10,
        }

    @classmethod
    def signal_cache_parts(cls, cfg: dict) -> str:
        return f"{cfg.get('swing')}|{cfg.get('swing_window')}"

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        cfg = self.cfg

        swing = cfg.get("swing", 0.30)
        window = cfg.get("swing_window", 10)

        roll_max_high = df["high"].rolling(window=window, min_periods=1).max()
        trigger_price = roll_max_high * (1 - swing)

        high_vals = df["high"].values
        date_vals = df["date"].values
        n = len(df)
        ref_high_dates = np.empty(n, dtype=object)
        for i in range(n):
            s = max(0, i - window + 1)
            idx = s + int(np.argmax(high_vals[s:i+1]))
            ref_high_dates[i] = str(pd.Timestamp(date_vals[idx]).date())

        price_in_range = (trigger_price >= df["low"]) & (trigger_price <= df["high"])
        buy_mask = price_in_range & (df["isST"] == "0") & trigger_price.notna()

        df["trigger_price"] = np.where(buy_mask, trigger_price, np.nan)
        df["signal"] = np.where(buy_mask, 1, 0)
        df["ref_high"] = roll_max_high
        df["ref_high_date"] = ref_high_dates
        return df

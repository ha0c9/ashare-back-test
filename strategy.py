"""
策略信号生成：计算买入触发价，判断当日是否可成交
"""

import pandas as pd
import numpy as np


class CustomStrategy:
    """
    买入条件（AND 逻辑）：
      1. 市值在 [market_cap_min, market_cap_max] 范围内
      2. 在 swing_window 天内，从最高价（high）下跌 >= swing
      3. 触发价 p = rolling_max_high * (1 - swing)
         若当日 low <= p <= high，则当日以 p 成交
      4. 非 ST 股票

    signal=1 表示当日可以 trigger_price 买入
    """

    def __init__(self, config: dict):
        self.config = config

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        cfg = self.config

        swing = cfg.get("swing", 0.30)
        window = cfg.get("swing_window", 10)

        # 在 window 天内的最高价（用 high 列）
        roll_max_high = df["high"].rolling(window=window, min_periods=1).max()
        trigger_price = roll_max_high * (1 - swing)

        # 参考最高价对应日期：向量化，用 apply 在 rolling 窗口内取 idxmax 对应的 date
        high_vals = df["high"].values
        date_vals = df["date"].values
        n = len(df)
        ref_high_dates = np.empty(n, dtype=object)
        for i in range(n):
            start = max(0, i - window + 1)
            idx = start + int(np.argmax(high_vals[start:i+1]))
            ref_high_dates[i] = str(pd.Timestamp(date_vals[idx]).date())

        # 触发价在当日高低价区间内
        price_in_range = (trigger_price >= df["low"]) & (trigger_price <= df["high"])

        buy_mask = (
            price_in_range
            & (df["isST"] == "0")
            & trigger_price.notna()
        )

        df["trigger_price"] = np.where(buy_mask, trigger_price, np.nan)
        df["signal"] = np.where(buy_mask, 1, 0)
        df["ref_high"] = roll_max_high
        df["ref_high_date"] = ref_high_dates
        return df

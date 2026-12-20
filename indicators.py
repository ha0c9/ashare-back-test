# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 haoc

"""
指标计算：市值、最高点回落（收盘价）、盘中高低振幅
"""

import pandas as pd
import numpy as np


def add_market_cap(df: pd.DataFrame, total_shares: float) -> pd.DataFrame:
    """添加流通市值列（元）。
    优先用换手率反推：流通股本 = volume / (turn/100)，市值 = 流通股本 * close
    fallback：total_shares * close
    """
    df = df.copy()
    if "turn" in df.columns and "volume" in df.columns:
        turn = pd.to_numeric(df["turn"], errors="coerce")
        vol = pd.to_numeric(df["volume"], errors="coerce")
        valid = turn > 0
        df["market_cap"] = 0.0
        df.loc[valid, "market_cap"] = (vol[valid] / (turn[valid] / 100) * df.loc[valid, "close"])
        # 对换手率为0的行 fallback 到 total_shares
        if total_shares > 0:
            df.loc[~valid, "market_cap"] = df.loc[~valid, "close"] * total_shares
    else:
        df["market_cap"] = df["close"] * total_shares
    return df


def add_drawdown_from_high(df: pd.DataFrame, window: int = 252) -> pd.DataFrame:
    """
    从近 N 日最高收盘价的回落幅度。
    drawdown_from_high = (rolling_max_close - close) / rolling_max_close
    """
    df = df.copy()
    rolling_max = df["close"].rolling(window=window, min_periods=1).max()
    df["rolling_high"] = rolling_max
    df["drawdown_from_high"] = (rolling_max - df["close"]) / rolling_max
    return df


def add_intraday_swing(df: pd.DataFrame, window: int = 20) -> pd.DataFrame:
    """
    在任意 <= window 天的滚动窗口内，盘中最高价到最低价的最大振幅。
    swing = (rolling_max_high - rolling_min_low) / rolling_max_high

    用 high 列的滚动最大值 和 low 列的滚动最小值 计算，
    捕捉窗口内出现过的最大高低落差。
    """
    df = df.copy()
    roll_high = df["high"].rolling(window=window, min_periods=1).max()
    roll_low = df["low"].rolling(window=window, min_periods=1).min()
    df["swing_high"] = roll_high
    df["swing_low"] = roll_low
    df["intraday_swing"] = (roll_high - roll_low) / roll_high.replace(0, np.nan)
    return df


def compute_all_indicators(df: pd.DataFrame, total_shares: float, config: dict) -> pd.DataFrame:
    """一次性计算所有策略所需指标。"""
    df = add_market_cap(df, total_shares)
    df = add_drawdown_from_high(df, window=config.get("drawdown_window", 252))
    df = add_intraday_swing(df, window=config.get("swing_window", 20))
    return df

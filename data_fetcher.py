# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 haoc

"""
BaoStock 数据获取层，支持智能增量缓存

缓存策略：
- K线：每只股票一个 {code}.csv，记录全量已拉取数据，按需增量补齐缺口
- 股票基本信息：{code}_basic.json，静态字段（IPO日期、股本）永久缓存
- API调用计数：_api_counter.txt
"""

import json
import os

import baostock as bs
import pandas as pd

from config import CACHE_DIR

_COUNTER_FILE = os.path.join(CACHE_DIR, "_api_counter.txt")
_FLOAT_COLS = ["open", "high", "low", "close", "preclose", "volume", "amount",
               "turn", "pctChg", "peTTM", "pbMRQ"]


def _ensure_cache_dir():
    os.makedirs(CACHE_DIR, exist_ok=True)


# ── API 调用计数 ──────────────────────────────────────────

def _read_counter() -> int:
    _ensure_cache_dir()
    try:
        with open(_COUNTER_FILE, "r") as f:
            return int(f.read().strip())
    except Exception:
        return 0


def _inc_counter(n: int = 1):
    count = _read_counter() + n
    try:
        with open(_COUNTER_FILE, "w") as f:
            f.write(str(count))
    except Exception:
        pass
    return count


def reset_counter():
    try:
        with open(_COUNTER_FILE, "w") as f:
            f.write("0")
    except Exception:
        pass


def get_counter() -> int:
    return _read_counter()


# ── K线缓存（全量单文件，增量合并）────────────────────────

def _kline_cache_path(code: str) -> str:
    return os.path.join(CACHE_DIR, f"{code.replace('.', '_')}.csv")


def _load_kline_cache(code: str) -> pd.DataFrame:
    path = _kline_cache_path(code)
    if not os.path.exists(path):
        return pd.DataFrame()
    df = pd.read_csv(path, parse_dates=["date"])
    for col in _FLOAT_COLS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "isST" in df.columns:
        df["isST"] = df["isST"].astype(str)
    if "tradestatus" in df.columns:
        df["tradestatus"] = df["tradestatus"].astype(str)
    return df


def _save_kline_cache(code: str, df: pd.DataFrame):
    df.to_csv(_kline_cache_path(code), index=False)


def _fetch_kline_api(code: str, start: str, end: str, adjustflag: str) -> pd.DataFrame:
    """直接调用 BaoStock API，不经过缓存。"""
    fields = "date,code,open,high,low,close,preclose,volume,amount,turn,tradestatus,pctChg,peTTM,pbMRQ,isST"
    _inc_counter()
    rs = bs.query_history_k_data_plus(
        code, fields,
        start_date=start, end_date=end,
        frequency="d", adjustflag=adjustflag
    )
    if rs.error_code != "0":
        print(f"  [WARN] {code} 数据获取失败: {rs.error_msg}")
        return pd.DataFrame()

    rows = []
    while rs.next():
        rows.append(rs.get_row_data())
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows, columns=rs.fields)
    for col in _FLOAT_COLS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df["date"] = pd.to_datetime(df["date"])
    df["isST"] = df["isST"].astype(str)
    df["tradestatus"] = df["tradestatus"].astype(str)
    return df


def fetch_kline(code: str, start: str, end: str, adjustflag: str = "2",
                use_cache: bool = True) -> pd.DataFrame:
    """
    获取日线 K 线数据。
    使用单文件增量缓存：只拉取缓存中缺失的日期段，合并后返回所需区间。
    """
    _ensure_cache_dir()
    req_start = pd.Timestamp(start)
    req_end = pd.Timestamp(end)

    if not use_cache:
        df = _fetch_kline_api(code, start, end, adjustflag)
        return df[df["tradestatus"] == "1"].reset_index(drop=True) if not df.empty else df

    cached = _load_kline_cache(code)

    if cached.empty:
        # 无缓存，全量拉取
        fresh = _fetch_kline_api(code, start, end, adjustflag)
        if fresh.empty:
            return pd.DataFrame()
        _save_kline_cache(code, fresh)
        df = fresh
    else:
        cache_min = cached["date"].min()
        cache_max = cached["date"].max()
        parts = [cached]
        fetched_any = False

        # 左侧缺口：请求起始早于缓存最早日期
        if req_start < cache_min:
            left_end = (cache_min - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
            left = _fetch_kline_api(code, start, left_end, adjustflag)
            if not left.empty:
                parts.append(left)
                fetched_any = True

        # 右侧缺口：请求结束晚于缓存最晚日期
        if req_end > cache_max:
            right_start = (cache_max + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
            right = _fetch_kline_api(code, right_start, end, adjustflag)
            if not right.empty:
                parts.append(right)
                fetched_any = True

        if fetched_any:
            df = pd.concat(parts, ignore_index=True)
            df = df.drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)
            _save_kline_cache(code, df)
        else:
            df = cached

    # 过滤正常交易日，截取请求区间
    df = df[df["tradestatus"] == "1"]
    df = df[(df["date"] >= req_start) & (df["date"] <= req_end)].reset_index(drop=True)
    return df


# ── 股票基本信息缓存（永久，静态字段不变）────────────────

def _basic_cache_path(code: str) -> str:
    return os.path.join(CACHE_DIR, f"{code.replace('.', '_')}_basic.json")


def fetch_stock_basic(code: str) -> dict:
    """
    获取股票基本信息（IPO日期、股本等）。
    结果永久缓存到 JSON 文件，静态字段不会变化。
    """
    _ensure_cache_dir()
    path = _basic_cache_path(code)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    _inc_counter()
    rs = bs.query_stock_basic(code=code)
    if rs.error_code != "0":
        return {}
    df = rs.get_data()
    if df.empty:
        return {}
    row = df.iloc[0].to_dict()
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(row, f, ensure_ascii=False)
    except Exception:
        pass
    return row


# ── 全市场股票列表 ────────────────────────────────────────

def fetch_all_stocks(date: str = "") -> pd.DataFrame:
    """
    获取指定日期的全市场股票列表（沪深A股）。
    结果按日期缓存，同一 date 只查一次 API。
    """
    _ensure_cache_dir()
    cache_key = date if date else "latest"
    cache_path = os.path.join(CACHE_DIR, f"all_stocks_{cache_key}.csv")
    if os.path.exists(cache_path):
        try:
            df = pd.read_csv(cache_path, dtype=str)
            if not df.empty:
                return df.reset_index(drop=True)
        except Exception:
            pass

    _inc_counter()
    rs = bs.query_all_stock(day=date)
    if rs.error_code != "0":
        print(f"  [WARN] 获取股票列表失败: {rs.error_msg}")
        return pd.DataFrame()
    df = rs.get_data()
    df = df[df["code"].str.match(r"(sh\.6|sz\.0|sz\.3)")]
    df = df.reset_index(drop=True)
    df.to_csv(cache_path, index=False)
    return df


def login():
    lg = bs.login()
    if lg.error_code != "0":
        raise RuntimeError(f"BaoStock 登录失败: {lg.error_msg}")
    print(f"  BaoStock 登录成功")


def logout():
    bs.logout()

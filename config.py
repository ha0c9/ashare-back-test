# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 haoc

"""
策略参数默认配置
"""

STRATEGY_CONFIG = {
    # 市值过滤（单位：元）
    "market_cap_min": 200e8, # 默认 200 亿
    "market_cap_max": 0,     # 0 = 不限上限

    # 止盈止损
    "take_profit": 0.20,     # 止盈 20%
    "stop_loss": 0.10,       # 止损 10%

    # 持仓管理
    "max_hold_days": 5,      # 强制卖出最长持有期（交易日）
    "extend_hold_days": 0,   # 延长持有天数（>0 时到期后不止损，再持有N天）
    # 动态仓位：按当日触发信号数分档（普通模式）
    "position_pct_1_3": 0.30,  # 1-3支触发时每笔仓位
    "position_pct_4":   0.25,  # 4支触发时每笔仓位
    "position_pct_5":   0.20,  # 5支触发时每笔仓位
    "position_pct_6p":  0.15,  # 6支及以上触发时每笔仓位

    # 交易成本
    "commission": 0.0005,    # 单边手续费 0.05%

    # 股票过滤
    "ipo_days": 365,         # 上市满 N 天才纳入（过滤新股）
    # 冷静期
    "cooldown_days": 0,          # 卖出后N个交易日内不再买入该股（0=不启用）
    "cooldown_loss_only": True,  # True=仅亏损卖出时触发冷静期，False=无论盈亏均触发
    # 多股同日触发时买入顺序："desc"=市值从高到低（默认），"asc"=市值从低到高
    "cap_sort_order": "desc",
}

# 信号缓存版本号：信号计算逻辑变更时递增，旧缓存自动失效
SIGNAL_CACHE_VERSION = 2

# 各策略专属默认参数（会在 _build_config 中合并到 STRATEGY_CONFIG 之上）
STRATEGY_DEFAULTS = {
    "s1": {
        "swing": 0.30,       # 回调幅度
        "swing_window": 10,  # 回调窗口（交易日）
    },
}

# 数据缓存目录
CACHE_DIR = "data/cache"

# 输出目录
OUTPUT_DIR = "output"

# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 haoc

"""
策略基类：所有策略必须继承此类
"""

from abc import ABC, abstractmethod
import pandas as pd


class BaseStrategy(ABC):
    def __init__(self, cfg: dict):
        self.cfg = cfg

    @abstractmethod
    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        输入：含 OHLCV + 指标列的 DataFrame
        输出：新增 signal / trigger_price / ref_high / ref_high_date 列
        """
        ...

    @classmethod
    def default_params(cls) -> dict:
        """该策略专属的默认参数，会在 _build_config 中合并到通用参数之上"""
        return {}

    @classmethod
    def signal_cache_parts(cls, cfg: dict) -> str:
        """
        返回影响信号形态的参数字符串，用于构建信号缓存 key。
        参数变化 → key 变化 → 旧缓存自动失效。
        """
        raise NotImplementedError

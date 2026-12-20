# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 haoc

from .strategy1 import Strategy1

# 策略注册表：strategy_id -> 策略类
# 添加新策略时在此注册，前端 Tab 和后端路由均依赖此表
STRATEGY_REGISTRY = {
    "s1": Strategy1,
    # "s2": Strategy2,  # 未来添加
}

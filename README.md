# A股回测系统

基于 BaoStock 日线数据的 A 股历史回测框架，支持多策略扩展。

---

## 目录

1. [环境要求与安装](#1-环境要求与安装)
2. [项目结构](#2-项目结构)
3. [系统概览](#3-系统概览)
4. [数据来源与缓存](#4-数据来源与缓存)
5. [股票池过滤器](#5-股票池过滤器)
6. [指标计算](#6-指标计算)
7. [策略列表](#7-策略列表)
8. [卖出策略（通用）](#8-卖出策略通用)
9. [仓位管理（通用）](#9-仓位管理通用)
10. [交易成本](#10-交易成本)
11. [绩效指标](#11-绩效指标)
12. [参数速查表](#12-参数速查表)
13. [缓存机制](#13-缓存机制)
14. [添加新策略](#14-添加新策略)

---

## 1. 环境要求与安装

### 1.1 Python 版本

Python **3.8 或以上**。推荐使用 3.10+。
下载链接 - [Python 3.14.4](https://www.python.org/ftp/python/3.14.4/python-3.14.4-amd64.exe)

```bash
# 测试安装是否成功，打开 Windows cmd
python --version
# 输出 Python 3.14.x
```

### 1.2 依赖库

| 库 | 最低版本 | 用途 |
|----|---------|------|
| `baostock` | 0.8.9 | A股历史数据接口（免费，无需注册） |
| `pandas` | 1.5.0 | 数据处理、K线 DataFrame |
| `numpy` | 1.23.0 | 指标计算、向量化运算 |
| `flask` | 2.3.0 | Web 服务器，提供页面和 API |

### 1.3 安装与启动

```bash
# 安装依赖（只需第一次）
pip install -r requirements.txt

# 启动服务
python server.py
```

浏览器访问 `http://localhost:5000`。

---

## 2. 项目结构

```
ashare-back-test/
├── server.py               # Flask 后端：API、SSE 进度推送、信号缓存调度
├── backtest_engine.py      # 通用回测引擎（仓位/资金管理，与策略解耦）
├── data_fetcher.py         # BaoStock 数据拉取 + 增量 K 线缓存
├── indicators.py           # 通用指标计算（市值、参考最高价等）
├── config.py               # 通用默认参数 + 各策略专属默认参数（STRATEGY_DEFAULTS）
├── report.py               # 回测报告生成（HTML + JSON）
├── main.py                 # 命令行入口（可选）
├── strategy.py             # 向后兼容 shim（指向 strategies/strategy1.py）
│
├── strategies/             # 策略模块目录
│   ├── __init__.py         # 策略注册表（STRATEGY_REGISTRY）
│   ├── base.py             # BaseStrategy 抽象基类
│   └── strategy1.py        # 策略1：短期回调买入
│
├── static/
│   └── index.html          # 前端页面（多策略 Tab，参数面板，结果展示）
│
├── test-input/             # 测试用股票代码文件
│   └── testinput.txt
│
├── data/                   # 运行时数据（不纳入版本控制）
│   └── cache/
│       ├── <code>.csv              # K线全量缓存
│       ├── <code>_basic.json       # 股票基本信息（永久缓存）
│       ├── all_stocks_<date>.csv   # 全市场股票列表（按日期缓存）
│       ├── _api_counter.txt        # API 调用计数
│       └── signals/
│           └── s1/<md5>.pkl        # 策略1 信号缓存（按参数哈希）
│
├── requirements.txt
├── .gitignore
└── README.md
```

---

## 3. 系统概览

本系统对沪深 A 股（主板、创业板、科创板）进行日线级别的历史回测。

**执行流程：**

```
获取股票池
    → 逐只拉取 K 线（增量缓存）
    → 拉取基本信息（永久缓存）
    → 新股过滤 / 市值过滤
    → 计算指标（市值、参考最高价、触发价）
    → 策略生成买入信号（信号缓存，按策略隔离）
    → 回测引擎逐日撮合（卖出 → 买入 → 记录净值）
    → 输出绩效报告
```

**多策略架构：**

- `BacktestEngine` 是通用引擎，负责仓位/资金管理，不含任何策略逻辑
- 每个策略继承 `BaseStrategy`，只实现 `generate_signals()`
- K 线/基本面缓存对所有策略共享；信号缓存按策略 ID 隔离（`signals/s1/`、`signals/s2/` 等）
- 前端每个策略一个 Tab，各自独立参数面板和结果区

---

## 4. 数据来源与缓存

- **数据源**：BaoStock（免费，日线前复权）
- **K 线字段**：`date / open / high / low / close / preclose / volume / amount / turn / pctChg / peTTM / pbMRQ / isST / tradestatus`
- **复权方式**：前复权（`adjustflag=2`）

### 缓存文件结构

```
data/cache/
├── sh_600000.csv              # K线全量缓存（每只股票一个文件，所有策略共享）
├── sh_600000_basic.json       # 股票基本信息（IPO日期、股本，永久缓存）
├── all_stocks_2024-01-01.csv  # 全市场股票列表（按日期缓存）
├── _api_counter.txt           # BaoStock API 调用计数
└── signals/
    ├── s1/<md5>.pkl           # 策略1 信号缓存
    └── s2/<md5>.pkl           # 策略2 信号缓存（未来）
```

---

## 5. 股票池过滤器

### 5.1 市场范围

只纳入沪深 A 股，排除北交所、基金、债券、指数：

| 代码前缀 | 市场 |
|---------|------|
| `sh.6xxxxx` | 沪市主板（含科创板 `sh.688xxx`） |
| `sz.0xxxxx` | 深市主板 |
| `sz.3xxxxx` | 创业板 |

### 5.2 新股过滤（`ipo_days`）

上市后满 `ipo_days` 个自然日之前不产生买入信号：

```
ipo_buy_start = ipo_date + ipo_days 天
```

- 若 `ipo_buy_start > 回测结束日`：整只股票跳过
- 若 `ipo_buy_start` 在回测区间内：信号截取从 `max(start, ipo_buy_start)` 开始
- 默认：`365` 天

### 5.3 市值过滤（`market_cap_min` / `market_cap_max`）

取回测区间**最后一个交易日**的流通市值进行过滤。

- 默认：最小 200 亿，不设上限（`market_cap_max=0`）

### 5.4 ST 过滤

`isST == "1"` 的交易日不产生买入信号（±5% 涨跌幅限制，退市风险高）。

---

## 6. 指标计算

### 6.1 流通市值（`market_cap`）

优先用换手率反推流通股本：

```
流通股本 = volume / (turn / 100)
market_cap = 流通股本 × close
```

若换手率为 0（停牌等），fallback 到 `total_shares × close`。

### 6.2 参考最高价（`ref_high` / `ref_high_date`）

在 `swing_window` 个交易日的滚动窗口内，找到 `high` 的最大值及其对应日期：

```
ref_high      = max(high[i-window+1 : i+1])
ref_high_date = 该最大值对应的日期
```

---

## 7. 策略列表

### 策略1：短期回调买入（`s1`）

**简介：** 利用短期内回调一定比例买入，通过筛选市值和参数化的止盈止损进行卖出。

**买入条件（AND 逻辑）：**

| 条件 | 说明 |
|------|------|
| `low ≤ trigger_price ≤ high` | 触发价在当日价格区间内 |
| `isST == "0"` | 非 ST 股票 |
| 未持有该股票 | 不加仓，同一股票只持一笔 |
| 当日未卖出该股票 | 当天卖出的股票当天不再买入 |
| 该参考高点未被使用过 | 同一 `(ref_high, ref_high_date)` 组合只触发一次 |

**触发价计算：**

```
trigger_price = rolling_max_high(swing_window) × (1 - swing)
```

当日 `low ≤ trigger_price ≤ high` 时，以 `trigger_price` 成交（限价单模拟）。

**策略专属参数：**

| 参数 | 默认值 | 说明 | 影响信号缓存 |
|------|-------|------|------------|
| `swing` | `0.30` | 从最高价回调幅度（30%） | ✅ |
| `swing_window` | `10` | 回调计算窗口（交易日） | ✅ |

**同日多信号排序：** 按流通市值排序（`cap_sort_order`：`desc` 大到小 / `asc` 小到大），依次买入直到资金不足。

---

## 8. 卖出策略（通用）

每个交易日**先执行卖出，再执行买入**，确保当日卖出的资金可用于当日买入。

卖出优先级：**止盈 > 止损（或延长）> 到期**

### 8.1 止盈（`take_profit`）

```
tp_price = entry_price × (1 + take_profit)
```

当日 `high ≥ tp_price` 且 `low ≤ tp_price ≤ high`，以 `tp_price` 卖出。默认 `20%`。

### 8.2 止损（`stop_loss`）

```
sl_price = entry_price × (1 - stop_loss)
```

当日 `low ≤ sl_price ≤ high`，以 `sl_price` 卖出。默认 `10%`。

若设置了 `extend_hold_days > 0`，首次触发止损时不卖出，改为激活延长持有期，在延长期内跳过止损判断。

### 8.3 强制到期（`max_hold_days`）

持有满 `max_hold_days` 个交易日后，以当日**收盘价**卖出。默认 `5` 个交易日。

若激活了延长持有期，到期天数为 `max_hold_days + extend_hold_days`。

### 8.4 回测结束强制平仓

回测结束日仍持有的仓位，以最后一个有数据的交易日收盘价平仓，标记为 `end_of_backtest`。

### 8.5 冷静期（`cooldown_days`）

卖出后 `cooldown_days` 个交易日内不再买入该股票。

- `cooldown_loss_only=True`（默认）：仅亏损卖出时触发冷静期
- `cooldown_loss_only=False`：无论盈亏均触发

---

## 9. 仓位管理（通用）

### 9.1 动态仓位（按当日触发信号数分档）

| 当日触发数 | 仓位参数 | 默认值 |
|-----------|---------|-------|
| 1–3 支    | `position_pct_1_3` | 30% |
| 4 支      | `position_pct_4`   | 25% |
| 5 支      | `position_pct_5`   | 20% |
| ≥6 支     | `position_pct_6p`  | 15% |

```
current_total = cash + Σ(持仓股 × 当日收盘价)
alloc = current_total × pct
shares = floor(alloc / trigger_price / lot) × lot
```

最后一笔若剩余资金不足设定仓位，则用全部剩余资金买满（不跳过）。

### 9.2 模拟模式（`sim_mode`）

每笔固定金额 `sim_amount`，无仓位限制，用于纯信号质量评估。

---

## 10. 交易成本

| 项目 | 说明 |
|------|------|
| 手续费 | 单边 `commission`（默认 0.05%），买卖均收 |
| 印花税 | 未单独建模，可通过调高 `commission` 近似 |
| 最小交易单位 | 普通股 100 股/手；科创板（`sh.688xxx`）200 股/手 |

---

## 11. 绩效指标

| 指标 | 计算方式 |
|------|---------|
| 总收益率 | `(最终净值 - 初始资金) / 初始资金` |
| 年化收益率 | `(1 + 总收益率)^(365/天数) - 1` |
| 最大回撤 | 净值曲线的最大峰谷跌幅 |
| 夏普比率 | `年化超额收益 / 年化波动率`（无风险利率 3%） |
| 胜率 | `盈利笔数 / 总交易笔数` |
| 盈亏比 | `平均盈利 / 平均亏损` |

---

## 12. 参数速查表

### 通用参数（所有策略共享）

| 参数 | 默认值 | 说明 | 影响信号缓存 |
|------|-------|------|------------|
| `market_cap_min` | `200e8` | 最小流通市值（元） | ❌ |
| `market_cap_max` | `0` | 最大流通市值（0=不限） | ❌ |
| `take_profit` | `0.20` | 止盈比例 | ❌ |
| `stop_loss` | `0.10` | 止损比例 | ❌ |
| `max_hold_days` | `5` | 最长持有天数（交易日） | ❌ |
| `extend_hold_days` | `0` | 延长持有天数 | ❌ |
| `position_pct_1_3` | `0.30` | 1-3支触发时每笔仓位 | ❌ |
| `position_pct_4` | `0.25` | 4支触发时每笔仓位 | ❌ |
| `position_pct_5` | `0.20` | 5支触发时每笔仓位 | ❌ |
| `position_pct_6p` | `0.15` | ≥6支触发时每笔仓位 | ❌ |
| `commission` | `0.0005` | 单边手续费 | ❌ |
| `ipo_days` | `365` | 上市满N天才纳入 | ❌ |
| `cooldown_days` | `0` | 卖出后冷静期（交易日） | ❌ |
| `cooldown_loss_only` | `True` | 仅亏损时触发冷静期 | ❌ |
| `cap_sort_order` | `"desc"` | 同日多信号买入顺序 | ❌ |
| `capital` | `100000` | 初始资金（元） | ❌ |

### 策略1 专属参数

| 参数 | 默认值 | 说明 | 影响信号缓存 |
|------|-------|------|------------|
| `swing` | `0.30` | 从最高价回调幅度 | ✅ |
| `swing_window` | `10` | 回调计算窗口（交易日） | ✅ |

> **影响信号缓存 ✅**：修改此参数会使该策略的信号缓存失效，需重新计算信号。
>
> **不影响信号缓存 ❌**：修改此参数直接复用已有信号，仅重跑回测引擎，速度极快。

---

## 13. 缓存机制

### K 线缓存（增量合并，所有策略共享）

每只股票维护一个全量 CSV 文件。请求某区间时：

1. 缓存为空 → 全量拉取，写入文件
2. 请求区间左侧超出缓存 → 只拉取左侧缺口，合并写回
3. 请求区间右侧超出缓存 → 只拉取右侧缺口，合并写回
4. 请求区间完全在缓存内 → 零 API 调用，直接切片返回

### 股票基本信息缓存（永久，所有策略共享）

IPO 日期、股本等静态字段写入 `{code}_basic.json`，后续所有回测直接读文件。

### 全市场股票列表缓存（按日期）

`fetch_all_stocks(date)` 的结果缓存到 `all_stocks_{date}.csv`，同一日期只查一次 API。

### 信号缓存（按策略隔离，按参数哈希 + 版本号）

缓存路径：`data/cache/signals/<strategy_id>/<md5>.pkl`

缓存键由版本号和该策略影响信号生成的参数组成，例如策略1：

```
MD5(v{SIGNAL_CACHE_VERSION} | code | swing | swing_window)
```

- 缓存内容为**全量历史信号**（不截断到回测区间），命中时直接截取 `[start, end]` 区间
- `SIGNAL_CACHE_VERSION`（在 `config.py` 中定义）递增时，所有旧缓存自动失效
- 不含 `start` / `end`：改变回测区间不会导致缓存失效

---

## 14. 添加新策略

1. **新建策略文件** `strategies/strategy2.py`，继承 `BaseStrategy`：

```python
from .base import BaseStrategy

class Strategy2(BaseStrategy):

    @classmethod
    def default_params(cls) -> dict:
        return {"my_param": 0.5}

    @classmethod
    def signal_cache_parts(cls, cfg: dict) -> str:
        # 只包含影响信号形态的参数
        return f"{cfg.get('my_param')}"

    def generate_signals(self, df):
        # 实现信号逻辑，返回含 signal/trigger_price/ref_high/ref_high_date 列的 df
        ...
```

2. **注册策略** `strategies/__init__.py`：

```python
from .strategy2 import Strategy2

STRATEGY_REGISTRY = {
    "s1": Strategy1,
    "s2": Strategy2,
}
```

3. **添加默认参数** `config.py`：

```python
STRATEGY_DEFAULTS = {
    "s1": {"swing": 0.30, "swing_window": 10},
    "s2": {"my_param": 0.5},
}
```

4. **前端添加 Tab** `static/index.html`：
   - 在导航栏加 `<div class="ntab" data-page="s2">策略2</div>`
   - 复制策略1的页面结构，改 ID 为 `pg-s2`，调整参数面板
   - 在 `getParams()` 中对应页面返回 `strategy_id: 's2'`

## 许可证

本仓库的回测代码以 [MITNC-1.0](LICENSE) 许可，SPDX 标识为 `LicenseRef-MITNC-1.0`。`test/` 里的 all-MiniLM-L6-v2 ONNX 模型仍按上游许可证使用，见 [NOTICE](NOTICE)。

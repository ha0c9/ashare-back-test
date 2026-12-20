# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 haoc

"""
入口：命令行参数解析 + 完整回测流程
用法：python main.py --start 2022-01-01 --end 2024-01-01 --capital 100000
"""

import argparse
import sys
import pandas as pd

import data_fetcher as fetcher
from indicators import compute_all_indicators
from strategy import CustomStrategy
from backtest_engine import BacktestEngine
from report import print_summary, save_reports
from config import STRATEGY_CONFIG


def parse_args():
    parser = argparse.ArgumentParser(description="A股自定义策略回测工具（基于 BaoStock）")
    parser.add_argument("--start", default="2022-01-01", help="回测开始日期 YYYY-MM-DD")
    parser.add_argument("--end", default="2024-01-01", help="回测结束日期 YYYY-MM-DD")
    parser.add_argument("--capital", type=float, default=100000.0, help="初始资金（元）")
    parser.add_argument("--codes", nargs="+", default=[], help="指定股票代码列表，如 sh.600000 sz.000001；不填则扫描全市场")
    parser.add_argument("--market-cap-min", type=float, default=None, help="最小市值（亿元）")
    parser.add_argument("--market-cap-max", type=float, default=None, help="最大市值（亿元）")
    parser.add_argument("--drawdown", type=float, default=None, help="最高点回落阈值，如 0.3 表示 30%%")
    parser.add_argument("--swing", type=float, default=None, help="盘中振幅阈值，如 0.2 表示 20%%")
    parser.add_argument("--swing-window", type=int, default=None, help="振幅滚动窗口（交易日），如 20")
    parser.add_argument("--no-cache", action="store_true", help="禁用本地数据缓存")
    parser.add_argument("--ipo-days", type=int, default=365, help="上市满 N 天才纳入回测，过滤新股（默认 365 天）")
    return parser.parse_args()


def build_config(args) -> dict:
    cfg = dict(STRATEGY_CONFIG)
    if args.market_cap_min is not None:
        cfg["market_cap_min"] = args.market_cap_min * 1e8
    if args.market_cap_max is not None:
        cfg["market_cap_max"] = args.market_cap_max * 1e8
    if args.drawdown is not None:
        cfg["drawdown_threshold"] = args.drawdown
    if args.swing is not None:
        cfg["swing_threshold"] = args.swing
    if args.swing_window is not None:
        cfg["swing_window"] = args.swing_window
    return cfg


def main():
    args = parse_args()
    cfg = build_config(args)
    use_cache = not args.no_cache

    print(f"\n{'='*50}")
    print(f"  A股回测工具  |  {args.start} ~ {args.end}")
    print(f"  初始资金: {args.capital:,.0f} 元")
    print(f"  策略参数:")
    print(f"    市值范围: {cfg['market_cap_min']/1e8:.0f}亿 ~ {cfg['market_cap_max']/1e8:.0f}亿")
    print(f"    最高点回落阈值: {cfg['drawdown_threshold']:.0%}")
    print(f"    盘中振幅阈值: {cfg['swing_threshold']:.0%}（窗口 {cfg['swing_window']} 天）")
    print(f"    新股过滤: 上市满 {args.ipo_days} 天")
    print(f"{'='*50}\n")

    fetcher.login()

    try:
        # 确定股票池
        if args.codes:
            stock_codes = args.codes
            print(f"  使用指定股票池: {len(stock_codes)} 只")
        else:
            print(f"  [1/4] 获取全市场股票列表...")
            all_stocks_df = fetcher.fetch_all_stocks(date=args.start)
            stock_codes = all_stocks_df["code"].tolist()
            print(f"  共 {len(stock_codes)} 只 A 股")

        # 获取数据 + 计算指标 + 生成信号
        print(f"\n  [2/4] 获取 K 线数据并计算指标...")
        strategy = CustomStrategy(cfg)
        stock_signals = {}
        total = len(stock_codes)

        for i, code in enumerate(stock_codes, 1):
            if i % 50 == 0 or i == total:
                print(f"    [{i}/{total}] 处理中...")

            df = fetcher.fetch_kline(code, args.start, args.end, use_cache=use_cache)
            if df.empty or len(df) < cfg.get("drawdown_window", 252) // 4:
                continue

            # 获取总股本 + 上市日期（用于市值计算和新股过滤）
            basic = fetcher.fetch_stock_basic(code)

            # 新股过滤：上市不满 ipo_days 天跳过
            ipo_date_str = basic.get("ipoDate", "")
            if ipo_date_str:
                try:
                    ipo_date = pd.to_datetime(ipo_date_str)
                    start_date = pd.to_datetime(args.start)
                    if (start_date - ipo_date).days < args.ipo_days:
                        continue
                except (ValueError, TypeError):
                    pass
            total_shares_str = basic.get("totalShares", "0")
            try:
                total_shares = float(total_shares_str) * 10000  # BaoStock 单位为万股
            except (ValueError, TypeError):
                total_shares = 0.0

            if total_shares <= 0:
                continue

            df = compute_all_indicators(df, total_shares, cfg)
            df = strategy.generate_signals(df)

            # 只保留有买入信号的股票（节省内存）
            if df["signal"].sum() > 0:
                stock_signals[code] = df[["date", "close", "signal", "market_cap",
                                          "drawdown_from_high", "intraday_swing"]].copy()

        print(f"\n  触发买入信号的股票数: {len(stock_signals)}")

        if not stock_signals:
            print("  未找到符合条件的股票，请调整策略参数后重试。")
            return

        # 运行回测
        print(f"\n  [3/4] 运行回测引擎...")
        engine = BacktestEngine(cfg, initial_capital=args.capital)
        result = engine.run(stock_signals)

        # 输出结果
        print(f"\n  [4/4] 生成报告...")
        print_summary(result["summary"])
        save_reports(result["trades"], result["equity_curve"], result["summary"])

    finally:
        fetcher.logout()
        print("\n  完成。")


if __name__ == "__main__":
    main()

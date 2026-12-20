# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 haoc

"""
Flask 后端：API + SSE 实时进度推送
启动：python server.py
"""

import hashlib
import json
import os
import pickle
import queue
import threading
import traceback
from datetime import datetime

import pandas as pd
from flask import Flask, Response, jsonify, request, send_from_directory

import data_fetcher as fetcher
from backtest_engine import BacktestEngine
from config import STRATEGY_CONFIG, STRATEGY_DEFAULTS, CACHE_DIR, SIGNAL_CACHE_VERSION
from indicators import compute_all_indicators
from report import to_json_safe
from strategies import STRATEGY_REGISTRY

app = Flask(__name__, static_folder="static")

# 全局回测状态
_backtest_lock = threading.Lock()
_backtest_running = False
_stop_flag = False
_progress_queue: queue.Queue = queue.Queue()
_last_result: dict = None   # 最近一次回测原始结果
_last_cfg: dict = None      # 最近一次回测参数

# 信号缓存目录（按策略隔离：signals/<strategy_id>/）
_SIGNAL_CACHE_BASE = os.path.join(CACHE_DIR, "signals")


def _signal_cache_dir(strategy_id: str) -> str:
    return os.path.join(_SIGNAL_CACHE_BASE, strategy_id)


def _signal_cache_key(code: str, cfg: dict, strategy_cls) -> str:
    """缓存键：版本号 + 代码 + 策略专属参数。版本号或参数变更时旧缓存自动失效"""
    parts = f"v{SIGNAL_CACHE_VERSION}|{code}|{strategy_cls.signal_cache_parts(cfg)}"
    return hashlib.md5(parts.encode()).hexdigest()


def _load_signal_cache(key: str, strategy_id: str):
    path = os.path.join(_signal_cache_dir(strategy_id), f"{key}.pkl")
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                return pickle.load(f)
        except Exception:
            return None
    return None


def _save_signal_cache(key: str, data, strategy_id: str):
    cache_dir = _signal_cache_dir(strategy_id)
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"{key}.pkl")
    try:
        with open(path, "wb") as f:
            pickle.dump(data, f)
    except Exception:
        pass


# ──────────────────────────────────────────────
# 静态页面
# ──────────────────────────────────────────────

@app.route("/favicon.ico")
def favicon():
    return "", 204


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


# ──────────────────────────────────────────────
# SSE 进度流
# ──────────────────────────────────────────────

def _sse(data: dict) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.route("/api/progress")
def progress():
    def stream():
        while True:
            try:
                msg = _progress_queue.get(timeout=30)
                yield _sse(msg)
                if msg.get("type") in ("done", "error", "stopped"):
                    break
            except queue.Empty:
                yield _sse({"type": "ping"})
            except GeneratorExit:
                break
            except Exception:
                break
    try:
        return Response(stream(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    except Exception:
        return Response("", status=200)


# ──────────────────────────────────────────────
# 启动回测
# ──────────────────────────────────────────────

@app.route("/api/backtest", methods=["POST"])
def start_backtest():
    global _backtest_running, _stop_flag

    with _backtest_lock:
        if _backtest_running:
            return jsonify({"error": "回测正在运行中"}), 409
        _backtest_running = True
        # 清空残留消息，避免新 SSE 连接收到上次的旧数据
        while not _progress_queue.empty():
            try:
                _progress_queue.get_nowait()
            except queue.Empty:
                break
        _stop_flag = False

    params = request.get_json(force=True)
    strategy_id = params.get("strategy_id", "s1")
    if strategy_id not in STRATEGY_REGISTRY:
        return jsonify({"error": f"未知策略: {strategy_id}"}), 400
    thread = threading.Thread(target=_run_backtest, args=(params, strategy_id), daemon=True)
    thread.start()
    return jsonify({"status": "started"})


@app.route("/api/stop", methods=["POST"])
def stop_backtest():
    global _stop_flag
    _stop_flag = True
    return jsonify({"status": "stopping"})


@app.route("/api/stats")
def api_stats():
    return jsonify({"api_calls": fetcher.get_counter()})


@app.route("/api/reset_counter", methods=["POST"])
def reset_counter():
    fetcher.reset_counter()
    return jsonify({"api_calls": 0})


def _push(msg: dict):
    _progress_queue.put(msg)


def _run_backtest(params: dict, strategy_id: str = "s1"):
    global _backtest_running, _stop_flag

    try:
        cfg = _build_config(params, strategy_id)
        start = params.get("start", "2023-01-01")
        end = params.get("end", "2024-01-01")
        capital = float(params.get("capital", 100000))
        ipo_days = int(params.get("ipo_days", 365))
        codes_input = params.get("codes", [])  # list of strings

        _push({"type": "log", "msg": f"回测参数已加载，开始获取股票池..."})

        fetcher.login()

        try:
            # 确定股票池
            if codes_input:
                stock_codes = []
                for c in codes_input:
                    c = c.strip()
                    if not c:
                        continue
                    if "." not in c:
                        c = c.zfill(6)
                        c = ("sh." if c.startswith("6") else "sz.") + c
                    stock_codes.append(c)
                _push({"type": "log", "msg": f"使用指定股票池：{len(stock_codes)} 只"})
            else:
                _push({"type": "log", "msg": "获取全市场股票列表..."})
                all_df = fetcher.fetch_all_stocks(date=start)
                stock_codes = all_df["code"].tolist()
                _push({"type": "log", "msg": f"共 {len(stock_codes)} 只 A 股（已排除北交所）"})

            total = len(stock_codes)
            strategy_cls = STRATEGY_REGISTRY[strategy_id]
            strategy = strategy_cls(cfg)
            stock_signals = {}
            code_names = {}  # code -> name

            # 过滤计数
            skip_no_data = 0
            skip_ipo = 0
            skip_cap = 0
            skip_no_signal = 0
            cache_hits = 0

            for i, code in enumerate(stock_codes, 1):
                if _stop_flag:
                    _push({"type": "stopped", "msg": "用户已停止回测"})
                    return

                if i % 20 == 0 or i == total:
                    name = code_names.get(code, "")
                    label = f"{code}({name})" if name else code
                    _push({"type": "progress", "current": i, "total": total,
                           "msg": f"[{i}/{total}] 处理 {label}"})

                # 信号缓存：key 不含日期，存覆盖 [fetch_start, today] 的信号
                sig_key = _signal_cache_key(code, cfg, strategy_cls)
                cached = _load_signal_cache(sig_key, strategy_id)

                # 计算本次需要的 fetch_start：start 往前推 swing_window*2 个自然日作为预热
                buf_days = cfg.get("swing_window", 10) * 2
                fetch_start = (pd.Timestamp(start) - pd.Timedelta(days=buf_days)).strftime("%Y-%m-%d")
                today = end  # 只拉到回测 end，本地已有则零 API 调用

                if cached is not None:
                    result_type = cached.get("result")
                    if result_type == "signal":
                        df_full = cached["df"]

                        # 旧缓存缺少 ref_high/ref_high_date，就地补算并更新缓存
                        if "ref_high" not in df_full.columns or "ref_high_date" not in df_full.columns:
                            window = cfg.get("swing_window", 10)
                            high_vals = df_full["high"].values
                            date_vals = df_full["date"].values
                            import numpy as np
                            n = len(df_full)
                            ref_highs = np.empty(n)
                            ref_high_dates = np.empty(n, dtype=object)
                            for _i in range(n):
                                _s = max(0, _i - window + 1)
                                _idx = _s + int(np.argmax(high_vals[_s:_i+1]))
                                ref_highs[_i] = high_vals[_idx]
                                ref_high_dates[_i] = str(pd.Timestamp(date_vals[_idx]).date())
                            df_full = df_full.copy()
                            df_full["ref_high"] = ref_highs
                            df_full["ref_high_date"] = ref_high_dates
                            cached["df"] = df_full
                            _save_signal_cache(sig_key, cached, strategy_id)

                        cache_start = df_full["date"].min()
                        cache_end = df_full["date"].max()
                        need_refresh = (
                            pd.Timestamp(end) > cache_end or          # 右侧不够新
                            pd.Timestamp(fetch_start) < cache_start   # 左侧不够早
                        )
                        if not need_refresh:
                            cache_hits += 1
                            code_names[code] = cached.get("name", "")
                            ipo_str = cached.get("ipo_date", "")
                            ipo_buy_start = None
                            if ipo_str:
                                try:
                                    ipo_buy_start = pd.to_datetime(ipo_str) + pd.Timedelta(days=ipo_days)
                                    if ipo_buy_start > pd.to_datetime(end):
                                        skip_ipo += 1
                                        continue
                                except Exception:
                                    pass
                            slice_start = max(pd.Timestamp(start), ipo_buy_start) if ipo_buy_start else pd.Timestamp(start)
                            df_slice = df_full[
                                (df_full["date"] >= slice_start) &
                                (df_full["date"] <= pd.Timestamp(end))
                            ].reset_index(drop=True)
                            if not df_slice.empty:
                                stock_signals[code] = df_slice
                            continue
                        # 否则 fall through 重算
                    elif result_type in ("skip_no_data", "skip_cap", "skip_no_signal"):
                        cache_hits += 1
                        if result_type == "skip_no_data":
                            skip_no_data += 1
                        elif result_type == "skip_cap":
                            skip_cap += 1
                            code_names[code] = cached.get("name", "")
                        else:
                            skip_no_signal += 1
                            code_names[code] = cached.get("name", "")
                        continue

                # 缓存未命中或需要刷新：拉 [fetch_start, today]（data_fetcher 内部只补缺口）
                df_full = fetcher.fetch_kline(code, fetch_start, today)
                if df_full.empty or len(df_full) < cfg.get("swing_window", 10):
                    skip_no_data += 1
                    _push({"type": "log", "msg": f"  [跳过] {code} 数据不足：{len(df_full)} 行"})
                    _save_signal_cache(sig_key, {"result": "skip_no_data"}, strategy_id)
                    continue

                basic = fetcher.fetch_stock_basic(code)
                name = basic.get("code_name", "")
                if name:
                    code_names[code] = name

                # 新股过滤：IPO + ipo_days 之前不买入；若该日期已超过回测结束日则整只跳过
                ipo_str = basic.get("ipoDate", "")
                ipo_buy_start = None   # 该股票允许买入的最早日期
                if ipo_str:
                    try:
                        ipo_buy_start = pd.to_datetime(ipo_str) + pd.Timedelta(days=ipo_days)
                        if ipo_buy_start > pd.to_datetime(end):
                            skip_ipo += 1
                            _push({"type": "log", "msg": f"  [跳过] {code} 新股过滤：上市满{ipo_days}天({ipo_buy_start.date()})已超过回测结束日"})
                            continue
                    except Exception:
                        ipo_buy_start = None

                # total_shares 仅作 fallback，主要靠 turn 字段推算市值
                shares_str = basic.get("totalShares", "0")
                try:
                    total_shares = float(shares_str) * 10000
                except (ValueError, TypeError):
                    total_shares = 0.0

                # 计算指标和信号（在 fetch_start~today 全段上计算，保证 rolling 预热）
                df_full = compute_all_indicators(df_full, total_shares, cfg)

                # 市值过滤：取回测区间末日市值
                cap_min = cfg.get("market_cap_min", 0)
                cap_max = cfg.get("market_cap_max", 0)
                df_range = df_full[(df_full["date"] >= pd.Timestamp(start)) & (df_full["date"] <= pd.Timestamp(end))]
                last_cap = df_range["market_cap"].dropna().iloc[-1] if not df_range.empty and df_range["market_cap"].notna().any() else 0
                if cap_max > 0:
                    cap_ok = cap_min <= last_cap <= cap_max
                else:
                    cap_ok = last_cap >= cap_min
                if not cap_ok:
                    skip_cap += 1
                    _push({"type": "log", "msg": f"  [跳过] {code} 市值不符：{last_cap/1e8:.1f}亿，要求{cap_min/1e8:.0f}~{'不限' if cap_max==0 else f'{cap_max/1e8:.0f}亿'}"})
                    _save_signal_cache(sig_key, {"result": "skip_cap", "name": name}, strategy_id)
                    continue

                df_full = strategy.generate_signals(df_full)

                # 存信号缓存（保留 fetch_start~today 全段，供后续截取）
                sig_cols = ["date", "open", "high", "low", "close",
                            "signal", "trigger_price", "market_cap", "ref_high", "ref_high_date"]
                sig_df_full = df_full[[c for c in sig_cols if c in df_full.columns]].copy()
                if sig_df_full["signal"].sum() > 0:
                    _save_signal_cache(sig_key, {"result": "signal", "name": name,
                                                  "ipo_date": ipo_str, "df": sig_df_full}, strategy_id)
                    slice_start = max(pd.Timestamp(start), ipo_buy_start) if ipo_buy_start else pd.Timestamp(start)
                    df_slice = sig_df_full[
                        (sig_df_full["date"] >= slice_start) &
                        (sig_df_full["date"] <= pd.Timestamp(end))
                    ].reset_index(drop=True)
                    if not df_slice.empty:
                        stock_signals[code] = df_slice
                else:
                    skip_no_signal += 1
                    _save_signal_cache(sig_key, {"result": "skip_no_signal", "name": name}, strategy_id)

            signal_count = len(stock_signals)
            if cache_hits:
                _push({"type": "log", "msg": f"信号缓存命中 {cache_hits} 只（跳过重复计算）"})
            _push({"type": "log", "msg":
                f"扫描完成：无数据/不足 {skip_no_data} 只，新股过滤 {skip_ipo} 只，"
                f"市值不符 {skip_cap} 只，无信号 {skip_no_signal} 只，触发信号 {signal_count} 只"})

            if signal_count > 0:
                signal_names = ", ".join(
                    f"{c}({code_names[c]})" if c in code_names else c
                    for c in list(stock_signals.keys())[:10]
                )
                _push({"type": "log", "msg": f"触发股票（前10）：{signal_names}"})

            if not stock_signals:
                cap_min_yi = cfg.get("market_cap_min", 0) / 1e8
                cap_max_yi = cfg.get("market_cap_max", 0) / 1e8
                swing_pct = cfg.get("swing", 0.3) * 100
                hints = []
                if skip_cap == total - skip_no_data - skip_ipo:
                    hints.append(f"所有股票均被市值过滤（当前：{cap_min_yi:.0f}~{'不限' if cap_max_yi == 0 else f'{cap_max_yi:.0f}'}亿）")
                if skip_no_signal == total - skip_no_data - skip_ipo - skip_cap:
                    hints.append(f"所有股票均无触发信号（当前跌幅：{swing_pct:.0f}%，窗口：{cfg.get('swing_window',10)}日）")
                hint_str = "；".join(hints) if hints else "请尝试放宽市值范围或降低跌幅要求"
                _push({"type": "done", "msg": f"未找到符合条件的股票：{hint_str}",
                       "result": {"summary": {}, "trades": [], "equity_curve": []}})
                return

            _push({"type": "log", "msg": "运行回测引擎..."})

            def progress_cb(cur, tot, msg):
                if cur % 20 == 0:
                    _push({"type": "engine_progress", "current": cur, "total": tot, "msg": msg})

            engine = BacktestEngine(cfg, initial_capital=capital, progress_cb=progress_cb)
            result = engine.run(stock_signals)
            json_result = to_json_safe(result)
            # 注入股票名称到每条交易记录
            for t in json_result.get("trades", []):
                c = t.get("code", "")
                if c in code_names:
                    t["name"] = code_names[c]
            # 注入股票名称到满仓跳过记录
            for t in json_result.get("skipped_buys", []):
                c = t.get("code", "")
                if c in code_names:
                    t["name"] = code_names[c]

            # 保存供导出使用
            global _last_result, _last_cfg
            _last_result = json_result
            _last_cfg = {**cfg, "start": start, "end": end, "capital": capital}

            _push({"type": "done", "msg": "回测完成", "result": json_result})

        finally:
            fetcher.logout()

    except Exception as e:
        _push({"type": "error", "msg": f"回测出错：{str(e)}", "detail": traceback.format_exc()})
    finally:
        with _backtest_lock:
            _backtest_running = False


def _build_config(params: dict, strategy_id: str = "s1") -> dict:
    cfg = dict(STRATEGY_CONFIG)
    # 合并该策略的专属默认参数
    cfg.update(STRATEGY_DEFAULTS.get(strategy_id, {}))
    mapping = {
        "swing": ("swing", float),
        "swing_window": ("swing_window", int),
        "market_cap_min": ("market_cap_min", float),
        "market_cap_max": ("market_cap_max", float),
        "take_profit": ("take_profit", float),
        "stop_loss": ("stop_loss", float),
        "max_hold_days": ("max_hold_days", int),
        "extend_hold_days": ("extend_hold_days", int),
        "position_pct_1_3": ("position_pct_1_3", float),
        "position_pct_4":   ("position_pct_4",   float),
        "position_pct_5":   ("position_pct_5",   float),
        "position_pct_6p":  ("position_pct_6p",  float),
        "commission": ("commission", float),
        "ipo_days": ("ipo_days", int),
        "sim_amount": ("sim_amount", float),
        "cooldown_days": ("cooldown_days", int),
    }
    for key, (cfg_key, cast) in mapping.items():
        if key in params and params[key] not in (None, ""):
            try:
                cfg[cfg_key] = cast(params[key])
            except (ValueError, TypeError):
                pass
    cfg["sim_mode"] = bool(params.get("sim_mode"))
    cfg["cap_sort_order"] = params.get("cap_sort_order", "desc")
    cfg["cooldown_loss_only"] = params.get("cooldown_loss_only", True) not in (False, "false", "0", 0)
    return cfg


# ──────────────────────────────────────────────
# 股票数据查询
# ──────────────────────────────────────────────

@app.route("/api/export_report")
def export_report():
    if _last_result is None:
        return jsonify({"error": "尚无回测结果，请先运行回测"}), 400
    from report import generate_html_report
    html = generate_html_report(_last_result, _last_cfg)
    return Response(html.encode("utf-8"), mimetype="text/html; charset=utf-8")


@app.route("/api/query_stock", methods=["POST"])
def query_stock():
    params = request.get_json(force=True)
    code = params.get("code", "").strip()
    start = params.get("start", "")
    end = params.get("end", "")

    # 自动补前缀：6开头=sh，0/3开头=sz
    if code and "." not in code:
        if code.startswith("6"):
            code = "sh." + code
        else:
            code = "sz." + code

    if not code or not start:
        return jsonify({"error": "缺少 code 或 start 参数"}), 400

    # 单日查询：end = start
    if not end:
        end = start

    fetcher.login()
    try:
        df = fetcher.fetch_kline(code, start, end, use_cache=True)
        if df.empty:
            return jsonify({"error": f"未获取到 {code} 在 {start}~{end} 的数据"}), 404

        basic = fetcher.fetch_stock_basic(code)
        stock_name = basic.get("code_name", "")

        # 用换手率反推流通市值：流通股本 = volume / (turn/100)，市值 = 流通股本 * close
        if "turn" in df.columns and "volume" in df.columns:
            turn = pd.to_numeric(df["turn"], errors="coerce")
            valid = turn > 0
            df["market_cap"] = None
            df.loc[valid, "market_cap"] = (
                df.loc[valid, "volume"] / (turn[valid] / 100) * df.loc[valid, "close"]
            ).round(0)
        else:
            df["market_cap"] = None
        df["date"] = df["date"].astype(str)

        # 区间汇总
        first_close = df["close"].iloc[0]
        last_close = df["close"].iloc[-1]
        range_return = (last_close - first_close) / first_close if first_close else 0

        max_high_idx = df["high"].idxmax()
        min_low_idx = df["low"].idxmin()

        summary = {
            "code": code,
            "name": stock_name,
            "start": start,
            "end": end,
            "range_return": round(range_return, 4),
            "max_high": df.loc[max_high_idx, "high"],
            "max_high_date": df.loc[max_high_idx, "date"],
            "min_low": df.loc[min_low_idx, "low"],
            "min_low_date": df.loc[min_low_idx, "date"],
            "total_volume": int(df["volume"].sum()),
        }

        cols = ["date", "open", "high", "low", "close", "pctChg", "volume", "market_cap"]
        records = df[[c for c in cols if c in df.columns]].to_dict(orient="records")

        return jsonify({"summary": summary, "daily": records})
    finally:
        fetcher.logout()


# ──────────────────────────────────────────────
# 解析上传的股票代码文件
# ──────────────────────────────────────────────

@app.route("/api/parse_codes", methods=["POST"])
def parse_codes():
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "未收到文件"}), 400
    content = f.read().decode("utf-8", errors="ignore")
    codes = [line.strip().zfill(6) for line in content.splitlines() if line.strip()]
    return jsonify({"codes": codes, "count": len(codes)})


if __name__ == "__main__":
    print("启动回测服务：http://localhost:5000")
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)

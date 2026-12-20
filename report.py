# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 haoc

"""
回测结果整理：序列化为可 JSON 传输的格式，以及文本报告生成
"""

import os
from datetime import datetime

import pandas as pd

from config import OUTPUT_DIR


def to_json_safe(result: dict) -> dict:
    """将回测结果转换为 JSON 可序列化格式"""
    trades_raw = result.get("trades", [])
    equity_raw = result.get("equity_curve", [])
    summary = result.get("summary", {})

    # trades 可能是 list[dict]（sim模式）或 DataFrame（normal模式）
    if isinstance(trades_raw, list):
        trades_df = pd.DataFrame(trades_raw) if trades_raw else pd.DataFrame()
    else:
        trades_df = trades_raw

    if isinstance(equity_raw, list):
        equity_df = pd.DataFrame(equity_raw) if equity_raw else pd.DataFrame()
    else:
        equity_df = equity_raw

    trades_records = []
    if not trades_df.empty:
        df = trades_df.copy()
        for col in ["entry_date", "exit_date"]:
            if col in df.columns:
                df[col] = df[col].astype(str)
        for col in ["entry_price", "exit_price", "pnl", "pnl_pct"]:
            if col in df.columns:
                df[col] = df[col].round(4)
        trades_records = df.to_dict(orient="records")

    equity_records = []
    if not equity_df.empty:
        df = equity_df.copy()
        df["date"] = df["date"].astype(str)
        for col in ["equity", "cash", "holdings"]:
            if col in df.columns:
                df[col] = df[col].round(2)
        equity_records = df.to_dict(orient="records")

    out = {
        "summary": summary,
        "trades": trades_records,
        "equity_curve": equity_records,
        "skipped_buys": result.get("skipped_buys", []),
    }
    if result.get("sim_mode"):
        out["sim_mode"] = True
    return out


def save_csv(result: dict):
    """保存 CSV 到 output 目录（可选调用）"""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    trades_df = result.get("trades", pd.DataFrame())
    equity_df = result.get("equity_curve", pd.DataFrame())
    summary = result.get("summary", {})

    if not trades_df.empty:
        trades_df.to_csv(os.path.join(OUTPUT_DIR, "trades.csv"), index=False, encoding="utf-8-sig")
    if not equity_df.empty:
        equity_df.to_csv(os.path.join(OUTPUT_DIR, "equity_curve.csv"), index=False, encoding="utf-8-sig")
    if summary:
        pd.DataFrame([summary]).to_csv(os.path.join(OUTPUT_DIR, "summary.csv"), index=False, encoding="utf-8-sig")


# ── 文本报告 ──────────────────────────────────────────────

def _tbl(headers: list, rows: list, col_align: list = None) -> str:
    """生成 ASCII 文本表格。col_align: 'l' 左对齐 / 'r' 右对齐，默认全左。"""
    if not rows:
        return "  （无数据）\n"
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))
    align = col_align or ["l"] * len(headers)

    def fmt_row(cells):
        parts = []
        for i, cell in enumerate(cells):
            s = str(cell)
            w = widths[i]
            parts.append(s.rjust(w) if align[i] == "r" else s.ljust(w))
        return "| " + " | ".join(parts) + " |"

    sep = "+-" + "-+-".join("-" * w for w in widths) + "-+"
    lines = [sep, fmt_row(headers), sep]
    for row in rows:
        lines.append(fmt_row(row))
    lines.append(sep)
    return "\n".join(lines) + "\n"


def _pct(v):
    return f"{v * 100:+.2f}%" if v is not None else "-"


def _money(v):
    return f"{v:,.2f}" if v is not None else "-"


def generate_text_report(result: dict, cfg: dict = None) -> str:
    """生成纯文本回测报告，使用 ASCII 表格。"""
    summary = result.get("summary", {})
    trades_raw = result.get("trades", [])
    trades_df = pd.DataFrame(trades_raw) if trades_raw else pd.DataFrame()
    skipped = result.get("skipped_buys", [])

    lines = []
    lines.append("=" * 68)
    lines.append("  A 股回测报告")
    lines.append(f"  生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("=" * 68)

    # ── 回测参数 ──
    if cfg:
        lines.append("\n【回测参数】\n")
        param_rows = [
            ["回测区间",    f"{cfg.get('start', '-')} ~ {cfg.get('end', '-')}"],
            ["初始资金",    _money(cfg.get("capital"))],
            ["Swing 幅度",  f"{cfg.get('swing', 0) * 100:.0f}%"],
            ["Swing 窗口",  f"{cfg.get('swing_window', '-')} 交易日"],
            ["市值范围",    f"{cfg.get('market_cap_min', 0) / 1e8:.0f}亿 ~ "
                            + (f"{cfg.get('market_cap_max') / 1e8:.0f}亿" if cfg.get('market_cap_max') else "不限")],
            ["止盈 / 止损", f"{cfg.get('take_profit', 0) * 100:.0f}% / {cfg.get('stop_loss', 0) * 100:.0f}%"],
            ["最长持有",    f"{cfg.get('max_hold_days', '-')} 交易日"],
            ["延长持有",    f"{cfg.get('extend_hold_days', 0)} 交易日"],
            ["仓位 1-3支",  f"{cfg.get('position_pct_1_3', 0)*100:.0f}%"],
            ["仓位 4支",    f"{cfg.get('position_pct_4',   0)*100:.0f}%"],
            ["仓位 5支",    f"{cfg.get('position_pct_5',   0)*100:.0f}%"],
            ["仓位 ≥6支",   f"{cfg.get('position_pct_6p',  0)*100:.0f}%"],
            ["手续费",      f"{cfg.get('commission', 0) * 100:.2f}%（单边）"],
            ["新股过滤",    f"上市满 {cfg.get('ipo_days', '-')} 天"],
        ]
        lines.append(_tbl(["参数", "值"], param_rows, ["l", "l"]))

    # ── 汇总指标 ──
    lines.append("\n【汇总指标】\n")
    exit_counts = summary.get("exit_counts", {})
    _exit_zh = {"take_profit": "止盈", "stop_loss": "止损",
                "max_hold_days": "到期", "end_of_backtest": "收尾"}
    exit_str = "  ".join(f"{_exit_zh.get(k, k)}:{v}" for k, v in exit_counts.items())
    summary_rows = [
        ["初始资金",   _money(summary.get("initial_capital"))],
        ["最终净值",   _money(summary.get("final_equity"))],
        ["总收益率",   _pct(summary.get("total_return"))],
        ["年化收益率", _pct(summary.get("annual_return"))],
        ["最大回撤",   _pct(summary.get("max_drawdown"))],
        ["夏普比率",   f"{summary.get('sharpe', 0):.3f}"],
        ["总交易笔数", str(summary.get("total_trades", 0))],
        ["胜率",       _pct(summary.get("win_rate"))],
        ["平均盈利",   _pct(summary.get("avg_win"))],
        ["平均亏损",   _pct(summary.get("avg_loss"))],
        ["盈亏比",     f"{summary.get('profit_factor', 0):.3f}"],
        ["出场分布",   exit_str or "-"],
    ]
    lines.append(_tbl(["指标", "值"], summary_rows, ["l", "r"]))

    # ── 交易明细 ──
    if not trades_df.empty:
        lines.append(f"\n【交易明细】（共 {len(trades_df)} 笔）\n")
        EXIT_ZH = {"take_profit": "止盈", "stop_loss": "止损",
                   "max_hold_days": "到期", "end_of_backtest": "收尾"}
        trade_rows = []
        for _, t in trades_df.iterrows():
            pnl_pct = t.get("pnl_pct", 0)
            pos_pct = t.get("position_pct_used", 0) or 0
            trade_rows.append([
                str(t.get("entry_date", ""))[:10],
                str(t.get("exit_date", ""))[:10],
                str(t.get("code", "")),
                str(t.get("name", "")) or "-",
                f"{t.get('entry_price', 0):.3f}",
                f"{t.get('exit_price', 0):.3f}",
                str(int(t.get("shares", 0))),
                f"{pos_pct*100:.1f}%" if pos_pct else "-",
                f"{t.get('pnl', 0):+,.2f}",
                f"{pnl_pct * 100:+.2f}%",
                EXIT_ZH.get(t.get("exit_reason", ""), t.get("exit_reason", "")),
            ])
        lines.append(_tbl(
            ["买入日", "卖出日", "代码", "名称", "买入价", "卖出价", "股数", "仓位%", "盈亏(元)", "盈亏%", "出场"],
            trade_rows,
            ["l", "l", "l", "l", "r", "r", "r", "r", "r", "r", "l"],
        ))

    # ── 各股汇总 ──
    if not trades_df.empty:
        lines.append("\n【各股汇总】\n")
        grp = trades_df.groupby("code").agg(
            name=("name", "first"),
            n=("pnl", "count"),
            pnl=("pnl", "sum"),
            wins=("pnl", lambda x: (x > 0).sum()),
            avg_pct=("pnl_pct", "mean"),
        ).reset_index().sort_values("pnl", ascending=False)
        stock_rows = []
        for _, r in grp.iterrows():
            stock_rows.append([
                r["code"],
                str(r.get("name", "")) or "-",
                str(int(r["n"])),
                f"{r['pnl']:+,.2f}",
                f"{r['wins'] / r['n'] * 100:.0f}%",
                f"{r['avg_pct'] * 100:+.2f}%",
            ])
        lines.append(_tbl(
            ["代码", "名称", "笔数", "总盈亏(元)", "胜率", "平均收益%"],
            stock_rows,
            ["l", "l", "r", "r", "r", "r"],
        ))

    # ── 满仓跳过 ──
    if skipped:
        lines.append(f"\n【满仓跳过】（共 {len(skipped)} 次）\n")
        skip_rows = [[s.get("date", ""), s.get("code", ""),
                      f"{s.get('trigger_price', 0):.3f}", s.get("reason", "")]
                     for s in skipped]
        lines.append(_tbl(["日期", "代码", "触发价", "原因"], skip_rows,
                          ["l", "l", "r", "l"]))

    lines.append("=" * 68)
    return "\n".join(lines) + "\n"


def generate_html_report(result: dict, cfg: dict = None) -> str:
    """生成 HTML 格式回测报告，可直接在浏览器打开或保存。"""
    summary = result.get("summary", {})
    trades_raw = result.get("trades", [])
    trades_df = pd.DataFrame(trades_raw) if trades_raw else pd.DataFrame()
    skipped = result.get("skipped_buys", [])
    equity_raw = result.get("equity_curve", [])

    EXIT_ZH = {"take_profit": "止盈", "stop_loss": "止损",
               "max_hold_days": "到期", "end_of_backtest": "收尾"}

    def tbl(headers, rows, align=None):
        if not rows:
            return "<p style='color:#888'>（无数据）</p>"
        align = align or ["l"] * len(headers)
        css = {"l": "text-align:left", "r": "text-align:right"}
        th = "".join(f"<th>{h}</th>" for h in headers)
        trs = ""
        for row in rows:
            cells = ""
            for i, cell in enumerate(row):
                a = css.get(align[i], "")
                cells += f"<td style='{a}'>{cell}</td>"
            trs += f"<tr>{cells}</tr>"
        return f"<table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>"

    def sec(title, content):
        return f"<section><h2>{title}</h2>{content}</section>"

    # 参数
    param_html = ""
    is_sim = result.get("sim_mode", False)
    if cfg:
        rows = [
            ["回测区间", f"{cfg.get('start','-')} ~ {cfg.get('end','-')}"],
            ["模式", f"模拟模式（每笔 {_money(cfg.get('sim_amount'))}）" if is_sim else "正常模式"],
        ]
        if not is_sim:
            rows.append(["初始资金", _money(cfg.get("capital"))])
        rows += [
            ["Swing 幅度", f"{cfg.get('swing',0)*100:.0f}%"],
            ["Swing 窗口", f"{cfg.get('swing_window','-')} 交易日"],
            ["市值范围", f"{cfg.get('market_cap_min',0)/1e8:.0f}亿 ~ " +
             (f"{cfg.get('market_cap_max')/1e8:.0f}亿" if cfg.get('market_cap_max') else "不限")],
            ["止盈 / 止损", f"{cfg.get('take_profit',0)*100:.0f}% / {cfg.get('stop_loss',0)*100:.0f}%"],
            ["最长持有", f"{cfg.get('max_hold_days','-')} 交易日"],
            ["延长持有", f"{cfg.get('extend_hold_days', 0)} 交易日"],
        ]
        if not is_sim:
            rows += [
                ["仓位 1-3支", f"{cfg.get('position_pct_1_3', 0)*100:.0f}%"],
                ["仓位 4支",   f"{cfg.get('position_pct_4',   0)*100:.0f}%"],
                ["仓位 5支",   f"{cfg.get('position_pct_5',   0)*100:.0f}%"],
                ["仓位 ≥6支",  f"{cfg.get('position_pct_6p',  0)*100:.0f}%"],
            ]
        rows += [
            ["手续费", f"{cfg.get('commission',0)*100:.2f}%（单边）"],
            ["新股过滤", f"上市满 {cfg.get('ipo_days','-')} 天"],
        ]
        param_html = sec("回测参数", tbl(["参数", "值"], rows))

    # 汇总
    exit_counts = summary.get("exit_counts", {})
    exit_str = "　".join(f"{EXIT_ZH.get(k,k)}: {v}" for k, v in exit_counts.items())
    if is_sim:
        s_rows = [
            ["总投入",     _money(summary.get("total_cost"))],
            ["总盈亏",     _money(summary.get("total_pnl"))],
            ["总收益率",   _pct(summary.get("total_return"))],
            ["总交易笔数", str(summary.get("total_trades", 0))],
            ["胜率",       _pct(summary.get("win_rate"))],
            ["平均盈利",   _pct(summary.get("avg_win"))],
            ["平均亏损",   _pct(summary.get("avg_loss"))],
            ["盈亏比",     f"{summary.get('profit_factor',0):.3f}"],
            ["出场分布",   exit_str or "-"],
        ]
    else:
        s_rows = [
        ["初始资金",   _money(summary.get("initial_capital"))],
        ["最终净值",   _money(summary.get("final_equity"))],
        ["总收益率",   _pct(summary.get("total_return"))],
        ["年化收益率", _pct(summary.get("annual_return"))],
        ["最大回撤",   _pct(summary.get("max_drawdown"))],
        ["夏普比率",   f"{summary.get('sharpe',0):.3f}"],
        ["总交易笔数", str(summary.get("total_trades", 0))],
        ["胜率",       _pct(summary.get("win_rate"))],
        ["平均盈利",   _pct(summary.get("avg_win"))],
        ["平均亏损",   _pct(summary.get("avg_loss"))],
        ["盈亏比",     f"{summary.get('profit_factor',0):.3f}"],
        ["出场分布",   exit_str or "-"],
    ]
    summary_html = sec("汇总指标", tbl(["指标", "值"], s_rows, ["l", "r"]))

    # 交易明细
    trade_html = ""
    if not trades_df.empty:
        t_rows = []
        for _, t in trades_df.iterrows():
            pnl = t.get("pnl", 0)
            pnl_pct = t.get("pnl_pct", 0)
            pos_pct = t.get("position_pct_used", 0) or 0
            color = "color:#3fb950" if pnl > 0 else ("color:#f85149" if pnl < 0 else "")
            t_rows.append([
                str(t.get("entry_date",""))[:10],
                str(t.get("exit_date",""))[:10],
                t.get("code",""),
                t.get("name","") or "-",
                f"{t.get('entry_price',0):.3f}",
                f"{t.get('exit_price',0):.3f}",
                str(int(t.get("shares",0))),
                f"{pos_pct*100:.1f}%" if pos_pct else "-",
                f"{t.get('ref_high',0):.3f}" if t.get("ref_high") else "-",
                str(t.get("ref_high_date","") or "-"),
                f"<span style='{color}'>{pnl:+,.2f}</span>",
                f"<span style='{color}'>{pnl_pct*100:+.2f}%</span>",
                EXIT_ZH.get(t.get("exit_reason",""), t.get("exit_reason","")),
            ])
        avg_pnl = trades_df["pnl"].mean()
        avg_pct = trades_df["pnl_pct"].mean()
        c1 = "color:#3fb950" if avg_pnl >= 0 else "color:#f85149"
        c2 = "color:#3fb950" if avg_pct >= 0 else "color:#f85149"
        avg_row = (f"<div style='margin-top:8px;font-size:12px;color:#8b949e;font-family:monospace'>"
                   f"均值：每笔盈亏 <span style='{c1}'>{avg_pnl:+,.2f} 元</span>"
                   f"　·　每笔收益率 <span style='{c2}'>{avg_pct*100:+.2f}%</span></div>")
        trade_html = sec(
            f"交易明细（共 {len(trades_df)} 笔）",
            tbl(["买入日","卖出日","代码","名称","买入价","卖出价","股数","仓位%","参考最高价","最高价日期","盈亏(元)","盈亏%","出场"],
                t_rows, ["l","l","l","l","r","r","r","r","r","l","r","r","l"]) + avg_row
        )

    # 各股汇总
    stock_html = ""
    if not trades_df.empty:
        grp = trades_df.groupby("code").agg(
            name=("name","first"), n=("pnl","count"),
            pnl=("pnl","sum"), wins=("pnl", lambda x:(x>0).sum()),
            avg_pct=("pnl_pct","mean"),
        ).reset_index().sort_values("pnl", ascending=False)
        s_rows2 = []
        for _, r in grp.iterrows():
            pnl = r["pnl"]
            color = "color:#3fb950" if pnl > 0 else ("color:#f85149" if pnl < 0 else "")
            s_rows2.append([
                r["code"], str(r.get("name","")) or "-",
                str(int(r["n"])),
                f"<span style='{color}'>{pnl:+,.2f}</span>",
                f"{r['wins']/r['n']*100:.0f}%",
                f"{r['avg_pct']*100:+.2f}%",
            ])
        stock_html = sec("各股汇总", tbl(
            ["代码","名称","笔数","总盈亏(元)","胜率","平均收益%"],
            s_rows2, ["l","l","r","r","r","r"]
        ))

    # 满仓跳过
    skip_html = ""
    if skipped:
        sk_rows = [[s.get("date",""), s.get("code",""),
                    f"{s.get('trigger_price',0):.3f}", s.get("reason","")]
                   for s in skipped]
        skip_html = sec(f"满仓跳过（共 {len(skipped)} 次）",
                        tbl(["日期","代码","触发价","原因"], sk_rows, ["l","l","r","l"]))

    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 资金曲线数据
    import json as _json
    ec_dates  = _json.dumps([str(r.get("date",""))[:10] for r in equity_raw])
    ec_equity = _json.dumps([round(float(r.get("equity", 0)), 2) for r in equity_raw])
    initial_capital = summary.get("initial_capital", 0)
    chart_html = ""
    if equity_raw:
        chart_html = f"""<section>
<h2>资金曲线</h2>
<canvas id="eqChart" style="width:100%;height:300px"></canvas>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4/dist/chart.umd.min.js"></script>
<script>
(function(){{
  var dates  = {ec_dates};
  var equity = {ec_equity};
  var base   = {initial_capital};
  var ctx = document.getElementById('eqChart').getContext('2d');
  new Chart(ctx, {{
    type: 'line',
    data: {{
      labels: dates,
      datasets: [{{
        label: '净值',
        data: equity.map(function(v){{ return (v/base).toFixed(4); }}),
        borderColor: '#58a6ff',
        backgroundColor: 'rgba(88,166,255,0.08)',
        borderWidth: 1.5,
        pointRadius: 0,
        fill: true,
        tension: 0.1
      }},{{
        label: '基准(1.0)',
        data: dates.map(function(){{ return 1; }}),
        borderColor: '#484f58',
        borderWidth: 1,
        borderDash: [4,4],
        pointRadius: 0,
        fill: false
      }}]
    }},
    options: {{
      responsive: true,
      interaction: {{ mode: 'index', intersect: false }},
      plugins: {{
        legend: {{ labels: {{ color: '#8b949e', boxWidth: 12 }} }},
        tooltip: {{
          callbacks: {{
            label: function(ctx){{
              return ctx.dataset.label + ': ' + ctx.parsed.y;
            }}
          }}
        }}
      }},
      scales: {{
        x: {{ ticks: {{ color:'#8b949e', maxTicksLimit:12 }}, grid: {{ color:'#21262d' }} }},
        y: {{ ticks: {{ color:'#8b949e' }}, grid: {{ color:'#21262d' }} }}
      }}
    }}
  }});
}})();
</script>
</section>"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>回测报告 {ts}</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:'Helvetica Neue',Arial,'PingFang SC','Microsoft YaHei',sans-serif;
     background:#0d1117;color:#c9d1d9;padding:24px;font-size:13px;line-height:1.6}}
h1{{font-size:18px;color:#e6edf3;margin-bottom:4px}}
.sub{{color:#8b949e;font-size:12px;margin-bottom:24px}}
section{{background:#161b22;border:1px solid #30363d;border-radius:8px;
         padding:16px 20px;margin-bottom:16px}}
h2{{font-size:12px;font-weight:600;color:#8b949e;text-transform:uppercase;
    letter-spacing:.8px;margin-bottom:12px}}
table{{width:100%;border-collapse:collapse;font-size:12px}}
thead tr{{background:#21262d}}
th{{padding:6px 10px;text-align:left;color:#8b949e;font-weight:500;
    border-bottom:1px solid #30363d;white-space:nowrap}}
td{{padding:5px 10px;border-bottom:1px solid #21262d;white-space:nowrap}}
tr:last-child td{{border-bottom:none}}
tr:hover td{{background:#1c2128}}
</style>
</head>
<body>
<h1>A 股回测报告</h1>
<div class="sub">生成时间：{ts}</div>
{param_html}
{summary_html}
{chart_html}
{trade_html}
{stock_html}
{skip_html}
</body>
</html>"""

"""期货多品种组合价差查看工具(任意条腿 + 任意系数).

用法:
    python co_spread.py <系数> <合约> [<系数> <合约> ...] <start_date> [end_date] [period]
                        [--freq 1d] [--chart auto|line|candle] [--precise]

示例:
    python co_spread.py 2 y2701 1 p2701 20260701 20260905 30 --precise
        -> 价差 = 2 * Y2701 - 1 * P2701 (豆油价格乘 2, 减去棕榈油价格乘 1)
           分三栏展示: Y2701 K线 / P2701 K线 / 组合价差 K线

    python co_spread.py 1 y2701 1 p2701 20260701 20260905 1d          # 日线
    python co_spread.py 2 y2701 1 p2701 20260701                      # end_date 缺省取今天
    python co_spread.py 1 a2701 1 m2701 1 y2701 20260701 20260905 60   # 三条腿

腿的写法(可混用):
    2 y2701        系数与合约分开写
    2*y2701        或写在一起(也支持 2xy2701)
    y2701          裸合约, 系数默认 1

正负号规则:
    未显式写符号时, 第一条腿为 +, 其余腿为 - (即"首腿减其余腿", 与上面的例子一致);
    显式写了符号则以显式符号为准, 可自由组合:
        python co_spread.py +1 y2701 +1 p2701 -2 oi2701 20260701 20260905 1d
        -> 价差 = 1*Y2701 + 1*P2701 - 2*OI2701

末尾的 period 参数指定行情下载的 K 线周期:
    纯数字        -> 分钟线, 如 5 / 10 / 30 / 60 / 120 => '5m' / ... / '120m'
    带单位        -> 直接透传, 如 '15m' / '1d' / '1w'
指定 period 时, 价差默认以 K 线图展示(可用 --chart line 强制曲线图);
不指定 period 时为日线 + 各腿收盘曲线/组合价差曲线的两栏图.

组合价差 K 线的 OHLC 由各腿同一根 K 线合成:
    open = Σ wi*oi ; close = Σ wi*ci
    high = Σ (wi>0 ? wi*hi : wi*li) ; low = Σ (wi>0 ? wi*li : wi*hi)
(high/low 是组合价差在该周期内的理论极值包络, 真实振幅不会超出但通常明显小于它)
加 --precise 会额外下载各腿 1 分钟数据, 用真实的分钟组合价差极值修正影线:
    python co_spread.py 2 y2701 1 p2701 20260701 20260905 30 --precise

数据从米筐(rqdatac)获取并以 pickle 形式缓存到本项目下的 spread_data/, 与 spread.py 共用缓存。
"""

import argparse
import datetime as dt
import os
import re
import sys

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from spread import (
    OHLC_COLS,
    PROJECT_DIR,
    _ensure_data,
    _format_x_axis,
    _is_intraday,
    _plot_candles,
    _slice,
    normalize_freq,
)

_DATE_RE = re.compile(r'\d{8}')
_NUM_RE = re.compile(r'[+-]?\d+(?:\.\d+)?')
_PAIR_RE = re.compile(r'([+-]?\d+(?:\.\d+)?)\s*[*x]\s*(\S+)', re.IGNORECASE)


class Leg:
    """一条腿: 系数 coef + 合约代码 code, weight 为带最终符号的权重."""

    def __init__(self, coef, code, explicit_sign):
        self.coef = coef
        self.code = code.upper()
        self.explicit_sign = explicit_sign
        self.weight = coef  # 最终符号由 apply_default_signs 决定

    def __repr__(self):
        return 'Leg({:+g}*{})'.format(self.weight, self.code)


def _fmt_coef(w):
    return str(int(w)) if float(w).is_integer() else '{:g}'.format(w)


def split_leg_args(argv):
    """从命令行前部切出各条腿, 返回 (legs, rest_argv).

    腿的部分在遇到第一个 8 位日期或第一个 '--xx' 选项时结束.
    """
    legs = []
    i, n = 0, len(argv)
    while i < n:
        tok = argv[i]
        if _DATE_RE.fullmatch(tok) or tok.startswith('--'):
            break

        m = _PAIR_RE.fullmatch(tok)
        if m:  # 2*y2701 / -1xp2701
            num = m.group(1)
            legs.append(Leg(float(num), m.group(2), num[0] in '+-'))
            i += 1
            continue

        if _NUM_RE.fullmatch(tok):  # 系数与合约分开写: 2 y2701
            if i + 1 >= n:
                raise SystemExit('系数 {} 后面缺少合约代码'.format(tok))
            nxt = argv[i + 1]
            if _DATE_RE.fullmatch(nxt) or _NUM_RE.fullmatch(nxt):
                raise SystemExit('系数 {} 后面应跟合约代码, 实际是 {}'.format(tok, nxt))
            legs.append(Leg(float(tok), nxt, tok[0] in '+-'))
            i += 2
            continue

        legs.append(Leg(1.0, tok, False))  # 裸合约, 系数默认 1
        i += 1

    if len(legs) < 2:
        raise SystemExit('至少需要两条腿, 例如: '
                         'python co_spread.py 2 y2701 1 p2701 20260701 20260905 30')
    return legs, argv[i:]


def apply_default_signs(legs):
    """未显式写符号时: 第一条腿为 +, 其余腿为 -; 有显式符号时以显式符号为准."""
    any_explicit = any(leg.explicit_sign for leg in legs)
    for k, leg in enumerate(legs):
        if leg.explicit_sign:
            leg.weight = leg.coef
        elif any_explicit:
            leg.weight = abs(leg.coef)  # 混写时, 没写符号的按 + 处理
        else:
            leg.weight = abs(leg.coef) if k == 0 else -abs(leg.coef)
    return legs


def expr_str(legs):
    """'2*Y2701 - 1*P2701'"""
    parts = []
    for k, leg in enumerate(legs):
        term = '{}*{}'.format(_fmt_coef(abs(leg.weight)), leg.code)
        if k == 0:
            parts.append(('-' if leg.weight < 0 else '') + term)
        else:
            parts.append(('- ' if leg.weight < 0 else '+ ') + term)
    return ' '.join(parts)


def expr_tag(legs):
    """用于文件名的紧凑表达式: '2Y2701-1P2701'"""
    out = []
    for k, leg in enumerate(legs):
        sign = '-' if leg.weight < 0 else ('' if k == 0 else '+')
        out.append('{}{}{}'.format(sign, _fmt_coef(abs(leg.weight)), leg.code))
    return ''.join(out)


def common_index(dfs):
    idx = dfs[0].index
    for df in dfs[1:]:
        idx = idx.intersection(df.index)
    return idx


def combo_close(legs, dfs, idx):
    """Σ wi * close_i, 按给定 idx 对齐."""
    s = pd.Series(0.0, index=idx)
    for leg, df in zip(legs, dfs):
        s = s + leg.weight * df.loc[idx, 'close'].astype(float)
    return s


def build_combo_ohlc(legs, dfs):
    """由各腿的 OHLC 合成组合价差 K 线 (Σ wi * legi)."""
    for leg, df in zip(legs, dfs):
        missing = [c for c in OHLC_COLS if c not in df.columns]
        if missing:
            raise RuntimeError(
                '{} 数据缺少字段 {}，无法合成组合价差 K 线'.format(leg.code, missing))

    idx = common_index(dfs)
    o = pd.Series(0.0, index=idx)
    c = pd.Series(0.0, index=idx)
    hi = pd.Series(0.0, index=idx)
    lo = pd.Series(0.0, index=idx)
    for leg, df in zip(legs, dfs):
        w = leg.weight
        a = df.loc[idx, OHLC_COLS].astype(float)
        o = o + w * a['open']
        c = c + w * a['close']
        # 权重为正时贡献自身 high/low, 为负时高低互换
        hi = hi + w * (a['high'] if w > 0 else a['low'])
        lo = lo + w * (a['low'] if w > 0 else a['high'])

    out = pd.DataFrame({'open': o, 'high': hi, 'low': lo, 'close': c}, index=idx).dropna()
    # 保险: 保证 high/low 包住 open/close
    out['high'] = out[OHLC_COLS].max(axis=1)
    out['low'] = out[OHLC_COLS].min(axis=1)
    return out.sort_index()


def refine_combo_hl(sp, legs, freq, start, end):
    """用 1 分钟组合价差修正 K 线的 high/low.

    包络法只是振幅上界, 往往明显高估影线; 这里把同周期内的 1 分钟组合价差
    取极值, 得到更接近真实的 high/low.
    """
    if freq == '1m':
        return sp

    mins = [_slice(_ensure_data(leg.code, '1m', start, end), start, end) for leg in legs]
    idx = common_index(mins)
    if len(idx) == 0:
        print('[warn] 1 分钟数据无重叠区间，保留包络 high/low')
        return sp

    d = combo_close(legs, mins, idx).dropna()
    if d.empty:
        print('[warn] 1 分钟数据无重叠区间，保留包络 high/low')
        return sp

    coarse = sp.index
    if _is_intraday(freq):
        # 分钟线以区间右端点标注, 1 分钟 bar 归入第一根不早于它的目标 K 线
        pos = np.searchsorted(coarse.values, d.index.values, side='left')
        keep = pos < len(coarse)
        d = d[keep]
        keys = coarse[pos[keep]]
    elif 'trading_date' in mins[0].columns:
        keys = pd.DatetimeIndex(pd.to_datetime(mins[0].loc[d.index, 'trading_date']).values)
    else:
        keys = d.index.normalize()

    g = d.groupby(keys)
    hi = g.max().reindex(coarse)
    lo = g.min().reindex(coarse)
    out = sp.copy()
    out['high'] = pd.concat([out['open'], out['close'], hi], axis=1).max(axis=1)
    out['low'] = pd.concat([out['open'], out['close'], lo], axis=1).min(axis=1)
    print('[info] 已用 1 分钟数据修正组合价差 K 线影线 (1m bars={})'.format(len(d)))
    return out


def parse_args(argv):
    legs, rest = split_leg_args(argv)
    apply_default_signs(legs)

    p = argparse.ArgumentParser(
        prog='co_spread.py',
        description='Plot multi-leg futures combination spread (sum of wi * legi)')
    p.add_argument('start_date', help='YYYYMMDD')
    p.add_argument('end_date', nargs='?', default=None,
                   help='YYYYMMDD; default = today')
    p.add_argument('period', nargs='?', default=None,
                   help="K线周期: 5/10/30/60/120(分钟) 或 '15m'/'1d'; 缺省为日线")
    p.add_argument('--freq', default=None,
                   help="bar frequency, e.g. '1d' (default), '10m', '30m'; 等价于 period")
    p.add_argument('--chart', choices=['auto', 'line', 'candle'], default='auto',
                   help='价差展示方式: auto=指定周期时用K线, 否则曲线')
    p.add_argument('--precise', action='store_true',
                   help='额外下载 1 分钟数据, 用真实分钟组合价差修正 K 线影线(更准, 但下载更慢)')
    args = p.parse_args(rest)

    # 允许 `co_spread.py 2 a 1 b 20260701 30` 这种省略 end_date 直接给周期的写法
    if args.period is None and args.end_date is not None \
            and not _DATE_RE.fullmatch(args.end_date):
        args.period = args.end_date
        args.end_date = None

    args.legs = legs
    return args


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parse_args(argv)
    legs = args.legs
    expr = expr_str(legs)
    start = args.start_date
    end = args.end_date or dt.date.today().strftime('%Y%m%d')

    period_given = args.period is not None or args.freq is not None
    freq = normalize_freq(args.period if args.period is not None else (args.freq or '1d'))
    use_candle = period_given if args.chart == 'auto' else (args.chart == 'candle')

    print('[combo] 组合价差 = {}   周期={}   区间={} -> {}'.format(expr, freq, start, end))
    dfs = [_slice(_ensure_data(leg.code, freq, start, end), start, end) for leg in legs]

    if use_candle:
        sp = build_combo_ohlc(legs, dfs)
        if sp.empty:
            print('No overlapping data in the requested range.')
            return 1
        if args.precise:
            sp = refine_combo_hl(sp, legs, freq, start, end)
        idx = sp.index
        spread = sp['close']
    else:
        sp = None
        spread = combo_close(legs, dfs, common_index(dfs)).dropna()
        if spread.empty:
            print('No overlapping data in the requested range.')
            return 1
        idx = spread.index

    print('\nSpread {}  ({})  {} -> {}  bars={}'.format(
        expr, freq, idx.min(), idx.max(), len(idx)))
    print('  min={:.2f}  max={:.2f}  mean={:.2f}  last={:.2f}'.format(
        spread.min(), spread.max(), spread.mean(), spread.iloc[-1]))

    fig_w = 12 if len(idx) <= 400 else min(30, 12 + len(idx) / 120)
    n_legs = len(legs)

    if use_candle:
        # n+1 栏: 每条腿各自的 K 线 + 组合价差 K 线, 共用同一条 x 轴
        fig_h = 3.2 * n_legs + 4.4
        fig, axes = plt.subplots(n_legs + 1, 1, figsize=(fig_w, fig_h), sharex=True,
                                 gridspec_kw={'height_ratios': [1] * n_legs + [1.3]})
        for ax, leg, df in zip(axes[:-1], legs, dfs):
            _plot_candles(ax, df.loc[idx, OHLC_COLS])
            ax.set_title('{}  K-line  ({})   weight={:+g}'.format(leg.code, freq, leg.weight))
            ax.grid(True, alpha=0.3)

        ax_sp = axes[-1]
        _plot_candles(ax_sp, sp)
        if sp['low'].min() < 0 < sp['high'].max():
            # 价差跨越 0 时才画零轴, 否则会把 K 线压扁在半张图里
            ax_sp.axhline(0, color='gray', linestyle='--', alpha=0.5)
        ax_sp.set_title('Combo spread K-line  {}  {}  ({} -> {})'.format(
            expr, freq, start, end))
        ax_sp.grid(True, alpha=0.3)
        _format_x_axis(ax_sp, idx, freq)
    else:
        fig, axes = plt.subplots(2, 1, figsize=(fig_w, 8), sharex=True)
        for leg, df in zip(legs, dfs):
            axes[0].plot(idx, df['close'].reindex(idx).values,
                         label='{} ({:+g})'.format(leg.code, leg.weight))
        axes[0].set_title('legs close  ({})'.format(freq))
        axes[0].legend()
        axes[0].grid(True, alpha=0.3)

        axes[1].plot(idx, spread.values, label=expr, color='tab:green')
        axes[1].axhline(0, color='gray', linestyle='--', alpha=0.5)
        axes[1].set_title('Combo spread  {}  ({} -> {})'.format(expr, start, end))
        axes[1].legend()
        axes[1].grid(True, alpha=0.3)

    plt.tight_layout()

    charts_dir = os.path.join(PROJECT_DIR, 'charts')
    os.makedirs(charts_dir, exist_ok=True)
    kind = 'cokline' if use_candle else 'cospread'
    suffix = '_precise' if (use_candle and args.precise) else ''
    save_path = os.path.join(
        charts_dir,
        '{}_{}_{}_{}_{}{}.png'.format(kind, expr_tag(legs), freq, start, end, suffix))
    plt.savefig(save_path, dpi=150, bbox_inches='tight')
    print('[saved] {}'.format(save_path))

    plt.show()
    return 0


if __name__ == '__main__':
    sys.exit(main())

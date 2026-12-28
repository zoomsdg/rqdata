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

价差口径 --mode (跨品种时尤其重要):
    核心区别:
        --mode value 影响组合金额的计算方式，图表纵轴表示相对期初的组合盈亏(元)，不再是单纯的报价差;
        --neutral 只负责按期初名义金额调整各腿手数，使名义金额尽量相等，不改变盈亏计算公式;
        因此，等名义金额的实际盈亏通常使用 --mode value --neutral (value 现为默认模式).
    price  直接按报价相加减: Σ wi * Pi. 只适合同品种跨期/单位相同的品种;
           跨品种时各腿单位、合约乘数不同, 数值没有经济含义.
    value  (默认) 按金额: Σ 手数i * Pi * 乘数i, 并减去期初值 => 曲线就是这组固定手数持仓的真实盈亏(元).
           系数视为"手数". 会打印各腿每手名义金额与名义金额中性配比;
           --neutral   以首腿手数为基准, 其余腿按期初名义金额中性自动配手数(取整)
           --mult SC=1000,BU=10   覆盖/补充合约乘数(内置表没有的品种会尝试向米筐查询)
    ratio  对数价差: ln(P1) - Σ βi * ln(Pi), 与价格水平、单位无关, 适合统计套利/均值回归分析.
           --beta auto (默认) 用区间内收盘价 OLS 回归估计 β (忽略命令行系数, 注意含后视偏差);
           --beta coef 直接用命令行系数作为 β.
           会画出均值 ±1σ/±2σ 带, 打印 z-score、均值回归半衰期与 Engle-Granger 式 ADF t 值.

    python co_spread.py 1 lu2701 1 fu2701 20261008 20261231 1d --mode value --neutral
    python co_spread.py sc2701 bu2701 20260701 20260905 1d --mode ratio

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
    _init_rq,
    _is_intraday,
    _plot_candles,
    _slice,
    normalize_freq,
)

_DATE_RE = re.compile(r'\d{8}')
_NUM_RE = re.compile(r'[+-]?\d+(?:\.\d+)?')
_PAIR_RE = re.compile(r'([+-]?\d+(?:\.\d+)?)\s*[*x]\s*(\S+)', re.IGNORECASE)

MODES = ('price', 'value', 'ratio')

# 合约乘数(每手多少个报价单位). 只收录常见品种; 表里没有的会尝试向米筐查询, 也可用 --mult 覆盖.
CONTRACT_MULTIPLIER = {
    # 上期所 / 上期能源
    'CU': 5, 'AL': 5, 'ZN': 5, 'PB': 5, 'NI': 1, 'SN': 1, 'AU': 1000, 'AG': 15,
    'RB': 10, 'WR': 10, 'HC': 10, 'SS': 5, 'FU': 10, 'BU': 10, 'RU': 10, 'SP': 10,
    'AO': 20, 'BR': 5,
    'SC': 1000, 'LU': 10, 'NR': 10, 'BC': 5, 'EC': 50,
    # 大商所
    'A': 10, 'B': 10, 'M': 10, 'Y': 10, 'P': 10, 'C': 10, 'CS': 10, 'RR': 10,
    'I': 100, 'J': 100, 'JM': 60, 'L': 5, 'V': 5, 'PP': 5, 'EG': 10, 'EB': 5,
    'PG': 20, 'LH': 16,
    # 郑商所
    'SR': 10, 'CF': 5, 'TA': 5, 'MA': 10, 'FG': 20, 'SA': 20, 'RM': 10, 'OI': 10,
    'AP': 10, 'UR': 20, 'SF': 5, 'SM': 5, 'PF': 5, 'PK': 5, 'CJ': 5, 'SH': 30, 'PX': 5,
    # 广期所
    'SI': 5, 'LC': 1,
    # 中金所
    'IF': 300, 'IH': 300, 'IC': 200, 'IM': 200,
    'T': 10000, 'TF': 10000, 'TS': 20000, 'TL': 10000,
}


class Leg:
    """一条腿: 系数 coef + 合约代码 code, weight 为带最终符号的权重.

    eff 为参与计算的有效权重: price/ratio 模式下等于 weight, value 模式下为 weight * 乘数.
    """

    def __init__(self, coef, code, explicit_sign):
        self.coef = coef
        self.code = code.upper()
        self.explicit_sign = explicit_sign
        self.weight = coef  # 最终符号由 apply_default_signs 决定
        self.eff = coef
        self.mult = 1.0

    def __repr__(self):
        return 'Leg({:+g}*{})'.format(self.weight, self.code)


def _fmt_coef(w):
    return str(int(w)) if float(w).is_integer() else '{:.4g}'.format(w)


def _identity(a):
    return a


def product_root(code):
    m = re.match(r'[A-Za-z]+', code)
    return m.group(0).upper() if m else code.upper()


def parse_mult_overrides(s):
    """'SC=1000,BU=10' -> {'SC': 1000.0, 'BU': 10.0}"""
    out = {}
    if not s:
        return out
    for part in s.split(','):
        part = part.strip()
        if not part:
            continue
        if '=' not in part:
            raise SystemExit('--mult 格式应为 品种=乘数, 例如 --mult SC=1000,BU=10 (收到 {})'.format(part))
        k, v = part.split('=', 1)
        out[k.strip().upper()] = float(v)
    return out


def get_multiplier(code, overrides):
    """返回 (乘数, 来源). 优先级: --mult > 内置表 > 米筐 instruments."""
    root = product_root(code)
    for key in (code.upper(), root):
        if key in overrides:
            return overrides[key], '--mult'
    if root in CONTRACT_MULTIPLIER:
        return float(CONTRACT_MULTIPLIER[root]), '内置表'
    try:
        _init_rq()
        import rqdatac
        m = float(rqdatac.instruments(code).contract_multiplier)
        return m, '米筐'
    except Exception as e:
        raise SystemExit('无法确定 {} 的合约乘数 ({}), 请用 --mult {}=<乘数> 指定'.format(code, e, root))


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


def expr_str(legs, mode='price'):
    """'2*Y2701 - 1*P2701';  ratio 模式: 'ln(SC2701) - 0.85*ln(BU2701)'"""
    parts = []
    for k, leg in enumerate(legs):
        c = abs(leg.weight)
        if mode == 'ratio':
            name = 'ln({})'.format(leg.code)
            term = name if c == 1 else '{}*{}'.format(_fmt_coef(c), name)
        else:
            term = '{}*{}'.format(_fmt_coef(c), leg.code)
        if k == 0:
            parts.append(('-' if leg.weight < 0 else '') + term)
        else:
            parts.append(('- ' if leg.weight < 0 else '+ ') + term)
    s = ' '.join(parts)
    if mode == 'value':
        s += '  [lots, PnL CNY]'
    return s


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


def combo_close(legs, dfs, idx, tf=_identity):
    """Σ eff_i * tf(close_i), 按给定 idx 对齐."""
    s = pd.Series(0.0, index=idx)
    for leg, df in zip(legs, dfs):
        s = s + leg.eff * tf(df.loc[idx, 'close'].astype(float))
    return s


def build_combo_ohlc(legs, dfs, tf=_identity):
    """由各腿的 OHLC 合成组合价差 K 线 (Σ eff_i * tf(legi)).

    tf 必须单调递增(恒等或 log), 这样按权重符号互换 high/low 的包络逻辑仍成立.
    """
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
        w = leg.eff
        a = tf(df.loc[idx, OHLC_COLS].astype(float))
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


def refine_combo_hl(sp, legs, freq, start, end, tf=_identity):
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

    d = combo_close(legs, mins, idx, tf).dropna()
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


def setup_value(legs, dfs, idx, args):
    """value 模式: 系数视为手数, eff = 手数 * 乘数; 打印名义金额并可选自动中性配比."""
    over = parse_mult_overrides(args.mult)
    t0 = idx[0]
    print('[value] 各腿合约乘数与每手名义金额 (按首根 K 线 {} 收盘价):'.format(t0))
    for leg, df in zip(legs, dfs):
        p = float(df.loc[t0, 'close'])
        leg.mult, src = get_multiplier(leg.code, over)
        leg.notional = p * leg.mult
        print('  {:<10} 乘数={:<6g} ({})  价格={:<10g} 每手名义={:>14,.0f} 元'.format(
            leg.code, leg.mult, src, p, leg.notional))

    base = legs[0]
    neutral = [abs(base.weight) * base.notional / leg.notional for leg in legs]
    print('[value] 名义金额中性配比 (以 {} {:g} 手为基准): {}'.format(
        base.code, abs(base.weight),
        ', '.join('{}≈{:.2f}手'.format(leg.code, n) for leg, n in zip(legs, neutral))))

    if args.neutral:
        for k, (leg, n) in enumerate(zip(legs, neutral)):
            if k == 0:
                continue
            lots = max(1, int(round(n)))
            if abs(lots - n) / n > 0.2:
                print('[warn] {} 中性手数 {:.2f} 取整为 {} 误差较大, '
                      '可放大首腿手数(如 {:g}) 以提高配比精度'.format(
                          leg.code, n, lots, abs(base.weight) * max(1, round(1 / n))))
            leg.weight = float(np.copysign(lots, leg.weight))
        print('[value] --neutral 采用手数: {}'.format(
            ', '.join('{}={:+g}'.format(leg.code, leg.weight) for leg in legs)))

    for leg in legs:
        leg.eff = leg.weight * leg.mult
    net = sum(leg.weight * leg.notional for leg in legs)
    gross = sum(abs(leg.weight) * leg.notional for leg in legs)
    print('[value] 期初净名义敞口={:,.0f} 元  总名义={:,.0f} 元  (净/总={:.1%})'.format(
        net, gross, net / gross if gross else 0))


def setup_ratio(legs, dfs, idx, args):
    """ratio 模式: eff = β, tf = log. --beta auto 时用 OLS 估计 β."""
    for leg, df in zip(legs, dfs):
        if (df.loc[idx, OHLC_COLS].astype(float) <= 0).any().any():
            raise SystemExit('{} 存在非正价格, 无法取对数 (ratio 模式不可用)'.format(leg.code))

    if args.beta == 'auto':
        lx = [np.log(df.loc[idx, 'close'].astype(float).values) for df in dfs]
        y = lx[0]
        A = np.column_stack([np.ones(len(y))] + lx[1:])
        if len(y) < len(legs) + 10:
            print('[warn] 样本仅 {} 根 K 线, OLS 估计的 β 不可靠'.format(len(y)))
        coef, *_ = np.linalg.lstsq(A, y, rcond=None)
        resid = y - A @ coef
        r2 = 1 - resid.var() / y.var() if y.var() > 0 else float('nan')
        legs[0].weight = 1.0
        for leg, b in zip(legs[1:], coef[1:]):
            leg.weight = -float(b)
        print('[ratio] OLS: ln {} = {:.4f} {}   R^2={:.3f}  bars={}'.format(
            legs[0].code, coef[0],
            ' '.join('{:+.4f}*ln {}'.format(b, leg.code) for leg, b in zip(legs[1:], coef[1:])),
            r2, len(y)))
        print('[ratio] 已忽略命令行系数; β 由整段区间拟合, 含后视偏差, 回测时请用滚动/样本外估计')

    for leg in legs:
        leg.eff = leg.weight


def mean_reversion_stats(s):
    """AR(1) 回归 Δs_t = a + b*s_{t-1}: 返回 (b 的 t 值, 半衰期[bar]).

    t 值即 Engle-Granger 第二步的 ADF(0 阶) 统计量; 两变量 5% 临界值约 -3.34.
    """
    lag = s.shift(1).dropna()
    ds = s.diff().dropna()
    if len(ds) < 10:
        return float('nan'), float('nan')
    X = np.column_stack([np.ones(len(lag)), lag.values])
    coef, *_ = np.linalg.lstsq(X, ds.values, rcond=None)
    resid = ds.values - X @ coef
    dof = len(ds) - 2
    sigma2 = (resid @ resid) / dof
    cov = sigma2 * np.linalg.inv(X.T @ X)
    b = coef[1]
    t = b / np.sqrt(cov[1, 1])
    half = -np.log(2) / b if b < 0 else float('inf')
    return t, half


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
    p.add_argument('--mode', choices=MODES, default='value',
                   help='price=报价直接加减; value=按金额(手数*价格*乘数)的盈亏; '
                        'ratio=对数价差 ln(P1)-Σβ*ln(Pi)')
    p.add_argument('--neutral', action='store_true',
                   help='value 模式: 以首腿手数为基准, 其余腿按期初名义金额中性配手数')
    p.add_argument('--mult', default=None,
                   help='value 模式: 覆盖合约乘数, 如 SC=1000,BU=10 (可写品种或具体合约)')
    p.add_argument('--beta', choices=['auto', 'coef'], default='auto',
                   help='ratio 模式: auto=OLS 估计 β (默认); coef=使用命令行系数')
    args = p.parse_args(rest)
    if args.mode != 'value' and (args.neutral or args.mult):
        p.error('--neutral / --mult 仅在 --mode value 下有效')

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
    mode = args.mode
    start = args.start_date
    end = args.end_date or dt.date.today().strftime('%Y%m%d')

    period_given = args.period is not None or args.freq is not None
    freq = normalize_freq(args.period if args.period is not None else (args.freq or '1d'))
    use_candle = period_given if args.chart == 'auto' else (args.chart == 'candle')

    print('[combo] 组合 = {}   口径={}   周期={}   区间={} -> {}'.format(
        expr_str(legs), mode, freq, start, end))
    dfs = [_slice(_ensure_data(leg.code, freq, start, end), start, end) for leg in legs]

    idx0 = common_index(dfs)
    if len(idx0) == 0:
        print('No overlapping data in the requested range.')
        return 1

    tf = _identity
    if mode == 'value':
        setup_value(legs, dfs, idx0, args)
    elif mode == 'ratio':
        tf = np.log
        setup_ratio(legs, dfs, idx0, args)
    expr = expr_str(legs, mode)

    if use_candle:
        sp = build_combo_ohlc(legs, dfs, tf)
        if sp.empty:
            print('No overlapping data in the requested range.')
            return 1
        if args.precise:
            sp = refine_combo_hl(sp, legs, freq, start, end, tf)
        idx = sp.index
        spread = sp['close']
    else:
        sp = None
        spread = combo_close(legs, dfs, idx0, tf).dropna()
        if spread.empty:
            print('No overlapping data in the requested range.')
            return 1
        idx = spread.index

    if mode == 'value':
        # 减去期初值 => 固定手数持仓自首根 K 线收盘以来的累计盈亏(元)
        base0 = float(spread.iloc[0])
        print('[value] 期初组合净值 Σ手数*价格*乘数 = {:,.0f} 元; 以下曲线为相对期初的盈亏'.format(base0))
        spread = spread - base0
        if sp is not None:
            sp = sp - base0

    print('\nSpread {}  ({})  {} -> {}  bars={}'.format(
        expr, freq, idx.min(), idx.max(), len(idx)))
    fmt = '{:.4f}' if mode == 'ratio' else ('{:,.0f}' if mode == 'value' else '{:.2f}')
    print('  min={}  max={}  mean={}  last={}'.format(
        *(fmt.format(v) for v in (spread.min(), spread.max(), spread.mean(), spread.iloc[-1]))))

    mu = sd = None
    if mode == 'ratio':
        mu, sd = float(spread.mean()), float(spread.std())
        z = (spread.iloc[-1] - mu) / sd if sd > 0 else float('nan')
        t, half = mean_reversion_stats(spread)
        print('  std={:.4f}  z(last)={:+.2f}  半衰期={:.1f} bars  ADF t={:.2f} '
              '(两腿 EG 5% 临界值约 -3.34, 越负越倾向均值回归)'.format(sd, z, half, t))
    elif mode == 'value':
        dd = spread - spread.cummax()
        print('  期末盈亏={:,.0f} 元  最大回撤={:,.0f} 元  bar 盈亏 std={:,.0f} 元'.format(
            spread.iloc[-1], dd.min(), spread.diff().std()))

    fig_w = 12 if len(idx) <= 400 else min(30, 12 + len(idx) / 120)
    n_legs = len(legs)
    ylabel = {'price': 'spread', 'value': 'PnL (CNY)', 'ratio': 'log spread'}[mode]

    def _decorate_spread_axis(ax, lo, hi):
        if mode == 'ratio':
            for k, ls in ((0, '-'), (1, '--'), (2, ':')):
                for sgn in ((1,) if k == 0 else (1, -1)):
                    ax.axhline(mu + sgn * k * sd, color='tab:purple', linestyle=ls, alpha=0.6,
                               label=('mean' if k == 0 else '±{}σ'.format(k)) if sgn == 1 else None)
            ax.legend(loc='best', fontsize=8)
        elif mode == 'value' or lo < 0 < hi:
            # 价差跨越 0 时才画零轴, 否则会把 K 线压扁在半张图里 (盈亏曲线总是画)
            ax.axhline(0, color='gray', linestyle='--', alpha=0.5)
        ax.set_ylabel(ylabel)

    if use_candle:
        # n+1 栏: 每条腿各自的 K 线 + 组合价差 K 线, 共用同一条 x 轴
        fig_h = 3.2 * n_legs + 4.4
        fig, axes = plt.subplots(n_legs + 1, 1, figsize=(fig_w, fig_h), sharex=True,
                                 gridspec_kw={'height_ratios': [1] * n_legs + [1.3]})
        for ax, leg, df in zip(axes[:-1], legs, dfs):
            _plot_candles(ax, df.loc[idx, OHLC_COLS])
            ax.set_title('{}  K-line  ({})   weight={:+.4g}'.format(leg.code, freq, leg.weight))
            ax.grid(True, alpha=0.3)

        ax_sp = axes[-1]
        _plot_candles(ax_sp, sp)
        _decorate_spread_axis(ax_sp, sp['low'].min(), sp['high'].max())
        ax_sp.set_title('Combo spread K-line  {}  {}  ({} -> {})'.format(
            expr, freq, start, end))
        ax_sp.grid(True, alpha=0.3)
        _format_x_axis(ax_sp, idx, freq)
    else:
        fig, axes = plt.subplots(2, 1, figsize=(fig_w, 8), sharex=True)
        normalize = mode != 'price'
        for leg, df in zip(legs, dfs):
            c = df['close'].reindex(idx).astype(float)
            if normalize:
                c = c / c.iloc[0] * 100  # 跨品种: 各腿归一到期初=100 便于对比涨跌幅
            axes[0].plot(idx, c.values, label='{} ({:+.4g})'.format(leg.code, leg.weight))
        axes[0].set_title('legs close{}  ({})'.format(' (rebased to 100)' if normalize else '', freq))
        axes[0].legend()
        axes[0].grid(True, alpha=0.3)

        axes[1].plot(idx, spread.values, label=expr, color='tab:green')
        axes[1].set_title('Combo spread  {}  ({} -> {})'.format(expr, start, end))
        _decorate_spread_axis(axes[1], spread.min(), spread.max())
        axes[1].legend(loc='best', fontsize=8)
        axes[1].grid(True, alpha=0.3)

    plt.tight_layout()

    charts_dir = os.path.join(PROJECT_DIR, 'charts')
    os.makedirs(charts_dir, exist_ok=True)
    kind = 'cokline' if use_candle else 'cospread'
    if mode != 'price':
        kind += '_' + mode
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

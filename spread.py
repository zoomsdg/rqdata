"""期货跨期价差查看工具.

用法:
    python spread.py <leg1> <leg2> <start_date> [end_date] [period] [--freq 1d] [--chart auto|line|candle]

示例:
    python spread.py ru2606 ru2609 20260401 20260505              # 日线 + 曲线图(原有行为)
    python spread.py ru2606 ru2609 20260401                       # end_date 缺省取最新
    python spread.py sp2611 sp2701 20260701 20260905 5            # 5 分钟 K 线 + 价差 K 线图
    python spread.py sp2611 sp2701 20260701 20260905 120          # 120 分钟
    python spread.py sp2611 sp2701 20260701 20260905 1d           # 日线 + 价差 K 线图

末尾的 period 参数指定行情下载的 K 线周期:
    纯数字        -> 分钟线, 如 5 / 10 / 30 / 60 / 120 => '5m' / ... / '120m'
    带单位        -> 直接透传, 如 '15m' / '1d' / '1w'
指定 period 时, 价差默认以 K 线图展示(可用 --chart line 强制曲线图),
图分三栏: 两条腿各自的 K 线 + 价差 K 线, 共用同一条 x 轴;
不指定 period 时, 仍是日线 + 上收盘曲线/下价差曲线的两栏图, 与原有行为完全一致.

价差 K 线的 OHLC 由两腿同一根 K 线合成:
    open = o1 - o2 ; close = c1 - c2 ; high = h1 - l2 ; low = l1 - h2
(high/low 为价差在该周期内的理论极值包络, 真实振幅不会超出该范围, 但通常明显小于它)
加 --precise 会额外下载 1 分钟数据, 用真实的分钟价差极值修正影线, 影线更贴近实盘:
    python spread.py sp2611 sp2701 20260701 20260905 30 --precise

数据从米筐(rqdatac)获取并以 pickle 形式缓存到本项目下的 spread_data/。
再次运行时优先读取本地缓存: 缓存前端已覆盖、只缺尾部时只增量下载缺的那几天
(从缓存最后一天起, 拼到缓存尾部); 前端也不覆盖时才整段重新下载。
请求截止到今天时, 即使缓存里已有今天的 bar 也会补取一次(防止盘中运行留下残缺数据)。
"""

import argparse
import datetime as dt
import os
import re
import sys

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from envconf import require  # 读取 .env 里的口令

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(PROJECT_DIR, 'spread_data')

RQ_USER = 'license'
# 米筐 license 不写进代码: 放在项目根目录 .env 的 password=... (见 .env.example),
# 或环境变量 password; 由 envconf 读取, 已有环境变量优先于 .env。
RQ_PASS = os.environ.get('password', '')

_RQ_INITED = False

UP_COLOR = '#d62728'    # 涨: 红
DOWN_COLOR = '#2ca02c'  # 跌: 绿

OHLC_COLS = ['open', 'high', 'low', 'close']


def _init_rq():
    global _RQ_INITED
    if _RQ_INITED:
        return
    import rqdatac
    rqdatac.init(username=RQ_USER, password=require('password', '米筐 license'))
    _RQ_INITED = True


def normalize_freq(period: str) -> str:
    """'5' -> '5m';  '120' -> '120m';  '1d'/'d'/'day' -> '1d';  '15m' -> '15m'."""
    p = str(period).strip().lower()
    if not p:
        raise ValueError('empty period')
    if p.isdigit():
        return f'{int(p)}m'
    if p in ('d', 'day', 'daily'):
        return '1d'
    if p in ('w', 'week', 'weekly'):
        return '1w'
    m = re.fullmatch(r'(\d+)\s*(m|min|d|day|w|week|h|hour)', p)
    if not m:
        raise ValueError(f'无法识别的 K 线周期: {period}')
    n, unit = int(m.group(1)), m.group(2)
    if unit in ('m', 'min'):
        return f'{n}m'
    if unit in ('h', 'hour'):
        return f'{n * 60}m'
    if unit in ('d', 'day'):
        return f'{n}d'
    return f'{n}w'


def _is_intraday(freq: str) -> bool:
    return freq.endswith('m')


def _cache_path(code: str, freq: str) -> str:
    return os.path.join(DATA_DIR, f'{code}_{freq}.pickle')


def _load_cache(code: str, freq: str):
    path = _cache_path(code, freq)
    if not os.path.exists(path):
        print(f'[source] {code} ({freq})  本地缓存不存在: {path}')
        return None
    try:
        df = pd.read_pickle(path)
        print(f'[source] {code} ({freq})  找到本地缓存: {path}  rows={len(df)}')
        return df
    except Exception as e:
        print(f'[warn] {code} ({freq})  读取缓存失败: {e}')
        return None


def _download(code: str, freq: str, start: str, end: str):
    _init_rq()
    import rqdatac
    print(f'[source] {code} ({freq})  连接米筐 rqdatad-pro.ricequant.com:16011 下载 {start} -> {end} ...')
    df = rqdatac.get_price(code, start_date=start, end_date=end, frequency=freq)
    if df is None or df.empty:
        return None
    if isinstance(df.index, pd.MultiIndex):
        df = df.droplevel(0)
    df.index = pd.to_datetime(df.index)
    return df.sort_index()


def _wide_window(freq: str, req_start_d: dt.date, req_end_d: dt.date):
    """下载区间: 日线仍取足够宽的窗口; 分钟线按请求区间前后各留 180 天, 避免请求过大."""
    today = dt.date.today()
    if not _is_intraday(freq):
        return '20100101', today.strftime('%Y%m%d')
    start = (req_start_d - dt.timedelta(days=180)).strftime('%Y%m%d')
    end = min(today, req_end_d + dt.timedelta(days=180)).strftime('%Y%m%d')
    return start, end


def _append_tail(code: str, freq: str, cached: pd.DataFrame, c_end: dt.date, need_end_d: dt.date):
    """增量更新: 只从米筐取缓存最后一天起到 need_end_d 的数据, 拼到缓存尾部并写回。

    从缓存最后一根 bar 的**日历日**重取(而不是次日): 期货分钟线按交易日取数, 夜盘
    bar 的日历日早于其交易日, 从这一天重取能保证不漏; 那一天若是盘中残缺数据也一并刷新。
    重叠部分以新数据为准。下载失败或无新数据时返回 None/原缓存, 由调用方决定是否降级。
    """
    start = c_end.strftime('%Y%m%d')
    end = need_end_d.strftime('%Y%m%d')
    try:
        new = _download(code, freq, start, end)
    except Exception as e:
        print(f'[warn] {code} ({freq})  增量下载失败: {e}')
        print(f'[source] {code} ({freq})  降级使用本地缓存'
              f'  [{cached.index.min().date()}, {c_end}]')
        return cached
    if new is None or new.empty:
        print(f'[source] {code} ({freq})  米筐无新数据, 使用本地缓存  [{cached.index.min().date()}, {c_end}]')
        return cached
    old_rows = len(cached)
    df = pd.concat([cached[cached.index < new.index.min()], new])
    df = df[~df.index.duplicated(keep='last')].sort_index()
    df.to_pickle(_cache_path(code, freq))
    print(f'[source] {code} ({freq})  增量更新 {start} -> {end}: 下载 {len(new)} 行, '
          f'缓存 {old_rows} -> {len(df)} 行  [{df.index.min().date()}, {df.index.max().date()}]')
    return df


def _minute_cache_current(code, freq, last, now):
    """按分钟线结束时间判断是否可能已有新线。未知周期保留原刷新逻辑。"""
    if not re.fullmatch(r'[1-9]\d*m', freq) or last.date() != now.date() or last > now:
        return False
    bond = re.match(r'^(?:T|TF|TS|TL)\d', code.upper())
    close = dt.time(15, 15) if bond else dt.time(15)
    if close <= now.time() < dt.time(21):
        return last.time() >= close
    if not bond and dt.time(10, 15) <= now.time() < dt.time(10, 30):
        return last.time() >= dt.time(10, 15)
    if dt.time(11, 30) <= now.time() < dt.time(13, 30):
        return last.time() >= dt.time(11, 30)
    # 仅在同一连续交易时段内按周期推算。跨休市时段或短尾线收盘时重新检查。
    periods = [(dt.time(9), dt.time(11, 30)), (dt.time(13, 30), close),
               (dt.time(21), dt.time(23))]
    if not bond and not re.match(r'^(?:IF|IH|IC|IM)\d', code.upper()):
        periods[:1] = [(dt.time(9), dt.time(10, 15)), (dt.time(10, 30), dt.time(11, 30))]
    return (now < last + dt.timedelta(minutes=int(freq[:-1]))
            and any(start < last.time() <= now.time() < end for start, end in periods))


def _ensure_data(code: str, freq: str, req_start: str, req_end: str) -> pd.DataFrame:
    """Return cached data covering [req_start, req_end], downloading if needed."""
    os.makedirs(DATA_DIR, exist_ok=True)
    cached = _load_cache(code, freq)

    req_start_d = dt.datetime.strptime(req_start, '%Y%m%d').date()
    req_end_d = dt.datetime.strptime(req_end, '%Y%m%d').date()
    # 请求区间末端若在未来, 只能覆盖到今天, 否则缓存永远判定为"不覆盖"而反复下载
    need_end_d = min(req_end_d, dt.date.today())

    today = dt.date.today()
    need_download = True
    if cached is not None and not cached.empty:
        c_start = cached.index.min().date()
        c_end = cached.index.max().date()
        if (c_start <= req_start_d and c_end >= need_end_d
                and (need_end_d < today or _minute_cache_current(
                    code, freq, cached.index.max(), dt.datetime.now()))):
            need_download = False
        elif c_start <= req_start_d:
            # 前端已覆盖, 只缺尾部: 增量下载
            fresh = _append_tail(code, freq, cached, c_end, need_end_d)
            if fresh is not None:
                return fresh
        else:
            print(f'[source] {code} ({freq})  缓存区间 [{c_start}, {c_end}] '
                  f'不覆盖请求区间 [{req_start_d}, {need_end_d}]，需重新下载')

    if not need_download:
        print(f'[source] {code} ({freq})  缓存命中，直接使用本地数据'
              f'  [{cached.index.min().date()}, {cached.index.max().date()}]')
        return cached

    wide_start, wide_end = _wide_window(freq, req_start_d, req_end_d)
    try:
        df = _download(code, freq, wide_start, wide_end)
    except Exception as e:
        print(f'[warn] {code} ({freq})  下载失败: {e}')
        if cached is not None and not cached.empty and cached.index.min().date() <= req_start_d:
            print(f'[source] {code} ({freq})  下载失败，降级使用本地缓存'
                  f'  [{cached.index.min().date()}, {cached.index.max().date()}]')
            return cached
        raise
    if df is None or df.empty:
        raise RuntimeError(f'rqdatac returned no data for {code} @ {freq}')
    df.to_pickle(_cache_path(code, freq))
    print(f'[source] {code} ({freq})  下载完成，已缓存到本地: {_cache_path(code, freq)}  rows={len(df)}')
    return df


def _slice(s, start: str, end: str):
    start_ts = pd.to_datetime(start)
    end_ts = pd.to_datetime(end) + pd.Timedelta(days=1)  # inclusive end day
    return s[(s.index >= start_ts) & (s.index < end_ts)]


def build_spread_ohlc(df1: pd.DataFrame, df2: pd.DataFrame) -> pd.DataFrame:
    """由两腿的 OHLC 合成价差 K 线 (leg1 - leg2)."""
    for name, df in (('leg1', df1), ('leg2', df2)):
        missing = [c for c in OHLC_COLS if c not in df.columns]
        if missing:
            raise RuntimeError(f'{name} 数据缺少字段 {missing}，无法合成价差 K 线')
    idx = df1.index.intersection(df2.index)
    a = df1.loc[idx, OHLC_COLS]
    b = df2.loc[idx, OHLC_COLS]
    out = pd.DataFrame({
        'open': a['open'] - b['open'],
        'high': a['high'] - b['low'],
        'low': a['low'] - b['high'],
        'close': a['close'] - b['close'],
    }, index=idx).dropna()
    # 保险: 保证 high/low 包住 open/close
    out['high'] = out[OHLC_COLS].max(axis=1)
    out['low'] = out[OHLC_COLS].min(axis=1)
    return out.sort_index()


def refine_spread_hl(sp: pd.DataFrame, leg1: str, leg2: str,
                     freq: str, start: str, end: str) -> pd.DataFrame:
    """用 1 分钟收盘价差修正 K 线的 high/low.

    包络法(h1-l2 / l1-h2)只是价差振幅的上界, 往往明显高估影线;
    这里把同周期内的 1 分钟价差取极值, 得到更接近真实的 high/low.
    """
    if freq == '1m':
        return sp
    m1 = _slice(_ensure_data(leg1, '1m', start, end), start, end)
    m2 = _slice(_ensure_data(leg2, '1m', start, end), start, end)
    idx = m1.index.intersection(m2.index)
    d = (m1.loc[idx, 'close'] - m2.loc[idx, 'close']).dropna()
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
    elif 'trading_date' in m1.columns:
        keys = pd.DatetimeIndex(pd.to_datetime(m1.loc[d.index, 'trading_date']).values)
    else:
        keys = d.index.normalize()

    g = d.groupby(keys)
    hi = g.max().reindex(coarse)
    lo = g.min().reindex(coarse)
    out = sp.copy()
    out['high'] = pd.concat([out['open'], out['close'], hi], axis=1).max(axis=1)
    out['low'] = pd.concat([out['open'], out['close'], lo], axis=1).min(axis=1)
    print(f'[info] 已用 1 分钟数据修正价差 K 线影线 (1m bars={len(d)})')
    return out


def _plot_candles(ax, df: pd.DataFrame):
    """在 ax 上以整数序号为 x 轴画蜡烛图 (红涨绿跌)."""
    n = len(df)
    x = np.arange(n)
    o = df['open'].to_numpy(dtype=float)
    h = df['high'].to_numpy(dtype=float)
    l = df['low'].to_numpy(dtype=float)
    c = df['close'].to_numpy(dtype=float)

    colors = np.where(c >= o, UP_COLOR, DOWN_COLOR)

    if n <= 60:
        width, lw = 0.6, 1.2
    elif n <= 250:
        width, lw = 0.7, 0.9
    elif n <= 800:
        width, lw = 0.8, 0.6
    else:
        width, lw = 1.0, 0.4

    ax.vlines(x, l, h, color=colors, linewidth=lw, zorder=2)

    span = float(np.nanmax(h) - np.nanmin(l)) or 1.0
    body = np.abs(c - o)
    body = np.where(body < span * 0.0015, span * 0.0015, body)  # 十字星也留一条实体
    ax.bar(x, body, bottom=np.minimum(o, c), width=width,
           color=colors, edgecolor=colors, linewidth=0, zorder=3)


def _format_x_axis(ax, index, freq: str):
    n = len(index)
    step = max(1, n // 16)
    ticks = list(range(0, n, step))
    fmt = '%m-%d %H:%M' if _is_intraday(freq) else '%Y-%m-%d'
    ax.set_xticks(ticks)
    ax.set_xticklabels([index[i].strftime(fmt) for i in ticks], rotation=30, ha='right')
    ax.set_xlim(-1, n)

    # x 轴是整数序号 + 固定刻度标签, 默认状态栏取不到 x 值; 这里换算回 K 线时间
    def format_coord(x, y):
        i = int(round(x))
        xs = index[i].strftime(fmt) if 0 <= i < n else ''
        return 'x={}  y={:.2f}'.format(xs, y)

    for a in ax.get_shared_x_axes().get_siblings(ax):
        a.format_coord = format_coord


def parse_args(argv):
    p = argparse.ArgumentParser(description='Plot futures calendar spread (leg1 - leg2)')
    p.add_argument('leg1', help='first leg contract code, e.g. ru2606')
    p.add_argument('leg2', help='second leg contract code, e.g. ru2609')
    p.add_argument('start_date', help='YYYYMMDD')
    p.add_argument('end_date', nargs='?', default=None,
                   help='YYYYMMDD; default = latest available')
    p.add_argument('period', nargs='?', default=None,
                   help="K线周期: 5/10/30/60/120(分钟) 或 '15m'/'1d'; 缺省为日线")
    p.add_argument('--freq', default=None,
                   help="bar frequency, e.g. '1d' (default), '10m', '30m'; 等价于 period")
    p.add_argument('--chart', choices=['auto', 'line', 'candle'], default='auto',
                   help='价差展示方式: auto=指定周期时用K线, 否则曲线')
    p.add_argument('--precise', action='store_true',
                   help='额外下载 1 分钟数据, 用真实分钟价差修正 K 线影线(更准, 但下载更慢)')
    args = p.parse_args(argv)

    # 允许 `spread.py a b 20260701 5` 这种省略 end_date 直接给周期的写法
    if args.period is None and args.end_date is not None \
            and not re.fullmatch(r'\d{8}', args.end_date):
        args.period = args.end_date
        args.end_date = None
    return args


def main(argv=None):
    args = parse_args(argv)
    leg1 = args.leg1.upper()
    leg2 = args.leg2.upper()
    start = args.start_date
    end = args.end_date or dt.date.today().strftime('%Y%m%d')

    period_given = args.period is not None or args.freq is not None
    freq = normalize_freq(args.period if args.period is not None else (args.freq or '1d'))
    use_candle = period_given if args.chart == 'auto' else (args.chart == 'candle')

    df1 = _slice(_ensure_data(leg1, freq, start, end), start, end)
    df2 = _slice(_ensure_data(leg2, freq, start, end), start, end)

    if use_candle:
        sp = build_spread_ohlc(df1, df2)
        if sp.empty:
            print('No overlapping data in the requested range.')
            return 1
        if args.precise:
            sp = refine_spread_hl(sp, leg1, leg2, freq, start, end)
        idx = sp.index
        spread = sp['close']
    else:
        sp = None
        spread = (df1['close'] - df2['close']).dropna()
        if spread.empty:
            print('No overlapping data in the requested range.')
            return 1
        idx = spread.index

    print(f'\nSpread {leg1} - {leg2}  ({freq})  '
          f'{idx.min()} -> {idx.max()}  bars={len(idx)}')
    print(f'  min={spread.min():.2f}  max={spread.max():.2f}  '
          f'mean={spread.mean():.2f}  last={spread.iloc[-1]:.2f}')

    fig_w = 12 if len(idx) <= 400 else min(30, 12 + len(idx) / 120)

    if use_candle:
        # 三栏: 两条腿各自的 K 线 + 价差 K 线, 共用 x 轴
        fig, axes = plt.subplots(3, 1, figsize=(fig_w, 11), sharex=True,
                                 gridspec_kw={'height_ratios': [1, 1, 1.3]})
        for ax, code, df in ((axes[0], leg1, df1), (axes[1], leg2, df2)):
            _plot_candles(ax, df.loc[idx, OHLC_COLS])
            ax.set_title(f'{code}  K-line  ({freq})')
            ax.grid(True, alpha=0.3)

        ax_sp = axes[2]
        _plot_candles(ax_sp, sp)
        if sp['low'].min() < 0 < sp['high'].max():
            # 价差跨越 0 时才画零轴, 否则会把 K 线压扁在半张图里
            ax_sp.axhline(0, color='gray', linestyle='--', alpha=0.5)
        ax_sp.set_title(f'Spread K-line  {leg1} - {leg2}  {freq}  ({start} -> {end})')
        ax_sp.grid(True, alpha=0.3)
        _format_x_axis(ax_sp, idx, freq)
    else:
        fig, axes = plt.subplots(2, 1, figsize=(fig_w, 8), sharex=True)
        axes[0].plot(idx, df1['close'].reindex(idx).values, label=leg1, color='tab:blue')
        axes[0].plot(idx, df2['close'].reindex(idx).values, label=leg2, color='tab:orange')
        axes[0].set_title(f'{leg1} vs {leg2}  close  ({freq})')
        axes[0].legend()
        axes[0].grid(True, alpha=0.3)

        axes[1].plot(idx, spread.values, label=f'{leg1} - {leg2}', color='tab:green')
        axes[1].axhline(0, color='gray', linestyle='--', alpha=0.5)
        axes[1].set_title(f'Spread  {leg1} - {leg2}  ({start} -> {end})')
        axes[1].legend()
        axes[1].grid(True, alpha=0.3)

    plt.tight_layout()

    charts_dir = os.path.join(PROJECT_DIR, 'charts')
    os.makedirs(charts_dir, exist_ok=True)
    kind = 'kline' if use_candle else 'spread'
    suffix = '_precise' if (use_candle and args.precise) else ''
    save_path = os.path.join(
        charts_dir, f'{kind}_{leg1}_{leg2}_{freq}_{start}_{end}{suffix}.png')
    plt.savefig(save_path, dpi=150, bbox_inches='tight')
    print(f'[saved] {save_path}')

    plt.show()
    return 0


if __name__ == '__main__':
    sys.exit(main())

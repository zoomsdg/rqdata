"""查看 spread_data/ 下缓存的行情 pickle.

用法:
    python peek.py PK88_5m                  # 按缓存名
    python peek.py PK88 5m                  # 合约 + 周期
    python peek.py spread_data/PK88_5m.pickle
    python peek.py PK88_5m --rows 20        # 多看几行
    python peek.py PK88_5m --day 20260918   # 只看某一天
    python peek.py --list                   # 列出所有缓存

在 notebook / 其它脚本里:
    from peek import peek
    df = peek('PK88_5m')                    # 打印概览并返回 DataFrame
    df = peek('PK88_5m', day='20260918')
"""

import argparse
import os
import sys

import numpy as np
import pandas as pd

from spread import DATA_DIR

# 行情里真正关心的列, 按这个顺序展示; 其余列(limit_up/settlement 等)默认折叠
CORE_COLS = ['open', 'high', 'low', 'close', 'volume', 'open_interest',
             'total_turnover', 'dominant_id']


def resolve_path(name, freq=None):
    """'PK88_5m' / 'PK88'+'5m' / 完整路径 -> 实际 pickle 路径。"""
    name = str(name).strip()
    if freq:
        name = '{}_{}'.format(name.rstrip('_'), str(freq).strip())
    if name.lower().endswith('.pickle') and os.path.exists(name):
        return name
    for cand in (name, name + '.pickle'):
        p = cand if os.path.isabs(cand) else os.path.join(DATA_DIR, cand)
        if os.path.exists(p):
            return p
    # 大小写/模糊兜底
    stem = os.path.basename(name).replace('.pickle', '').upper()
    if os.path.isdir(DATA_DIR):
        for f in sorted(os.listdir(DATA_DIR)):
            if f.replace('.pickle', '').upper() == stem:
                return os.path.join(DATA_DIR, f)
    raise SystemExit('找不到缓存: {}\n用 python peek.py --list 看现有的'.format(name))


def list_caches(pattern=None):
    """列出 spread_data/ 下的缓存(按修改时间倒序)。"""
    if not os.path.isdir(DATA_DIR):
        raise SystemExit('缓存目录不存在: {}'.format(DATA_DIR))
    rows = []
    for f in os.listdir(DATA_DIR):
        if not f.endswith('.pickle'):
            continue
        if pattern and pattern.upper() not in f.upper():
            continue
        p = os.path.join(DATA_DIR, f)
        rows.append((f, os.path.getsize(p) / 1024, os.path.getmtime(p)))
    rows.sort(key=lambda r: -r[2])
    print('{:<28} {:>10}  {}'.format('缓存', '大小(KB)', '更新时间'))
    for f, kb, mt in rows:
        print('{:<28} {:>10.0f}  {}'.format(
            f, kb, pd.Timestamp(mt, unit='s').strftime('%Y-%m-%d %H:%M')))
    print('\n共 {} 个'.format(len(rows)))
    return [r[0] for r in rows]


def _trading_day(idx):
    """夜盘(>=20:00)归到次一自然日, 与交易所交易日口径一致。"""
    d = idx.normalize()
    return pd.Index(np.where(idx.hour >= 20, d + pd.Timedelta(days=1), d))


def _describe_sessions(idx):
    """交易时段结构: 有无夜盘、每日 bar 数、时段分布。"""
    hours = sorted(set(idx.hour))
    has_night = any(h >= 21 or h <= 2 for h in hours)
    per_day = pd.Series(1, index=range(len(idx))).groupby(_trading_day(idx)).size()
    print('\n--- 交易时段 ---')
    print('夜盘      : {}'.format('有' if has_night else '无'))
    print('出现的小时: {}'.format(hours))
    print('每日 bar 数: 中位 {:.0f}  最少 {}  最多 {}  (共 {} 个交易日)'.format(
        per_day.median(), per_day.min(), per_day.max(), len(per_day)))
    odd = per_day[per_day < per_day.median() * 0.5]
    if len(odd):
        print('bar 数明显偏少的交易日(半天/停牌?): {}'.format(
            ', '.join(str(d.date()) for d in odd.index[:8])
            + (' ...' if len(odd) > 8 else '')))


def _describe_quality(df):
    """数据质量: 缺失、重复、零成交、涨跌停、时间跳档。"""
    print('\n--- 数据质量 ---')
    na = df.isna().sum()
    na = na[na > 0]
    print('缺失值    : {}'.format(dict(na) if len(na) else '无'))

    dup = int(df.index.duplicated().sum())
    print('重复时间戳: {}'.format(dup if dup else '无'))
    print('索引是否递增: {}'.format('是' if df.index.is_monotonic_increasing else '否 <- 异常'))

    if 'volume' in df:
        z = int((df['volume'] == 0).sum())
        print('零成交 bar : {} 根 ({:.2%})'.format(z, z / max(len(df), 1)))
    if {'high', 'low'} <= set(df.columns):
        flat = int((df['high'] == df['low']).sum())
        print('H==L 的 bar: {} 根 ({:.2%})  <- 涨跌停或无波动, 微观结构指标在这些 bar 上失效'
              .format(flat, flat / max(len(df), 1)))

    gaps = pd.Series(df.index).diff().dropna()
    if len(gaps):
        step = gaps.mode().iloc[0]
        big = gaps[gaps > step * 3]
        print('主要 bar 间隔: {}  (跨越收盘/周末的大间隔 {} 处)'.format(step, len(big)))


def _describe_dominant(df):
    """主力连续合约: dominant_id 的换月点。"""
    if 'dominant_id' not in df.columns:
        return
    did = df['dominant_id'].astype(str)
    chg = did[did != did.shift(1)]
    print('\n--- 主力合约(dominant_id) ---')
    print('涉及合约  : {}'.format(sorted(set(did))))
    print('换月点    :')
    for ts, code in chg.items():
        i = df.index.get_loc(ts)
        note = ''
        if i > 0 and 'close' in df.columns:
            prev, cur = df['close'].iloc[i - 1], df['close'].iloc[i]
            if np.isfinite(prev) and np.isfinite(cur) and prev > 0:
                note = '  价格跳变 {:+.2%}'.format(cur / prev - 1)
            if 'open_interest' in df.columns:
                po, co = df['open_interest'].iloc[i - 1], df['open_interest'].iloc[i]
                if np.isfinite(po) and po > 0:
                    note += '  持仓 {:.0f} -> {:.0f} ({:+.0%})'.format(po, co, co / po - 1)
        print('  {}  {}{}'.format(ts, code, note))


def peek(name, freq=None, rows=5, day=None, full=False, quiet=False):
    """打印缓存概览并返回 DataFrame。

    name  缓存名('PK88_5m')、合约名('PK88' 配合 freq)或完整路径
    rows  头尾各显示几行
    day   只看某一天, 'YYYYMMDD'
    full  显示全部列(默认只显示 CORE_COLS 里有的)
    """
    path = resolve_path(name, freq)
    df = pd.read_pickle(path)
    if not isinstance(df, pd.DataFrame):
        print('[warn] 该 pickle 不是 DataFrame, 而是 {}'.format(type(df)))
        print(df)
        return df

    if not isinstance(df.index, pd.DatetimeIndex):
        try:
            df.index = pd.to_datetime(df.index)
        except Exception:
            pass

    if quiet:
        return df

    print('=' * 78)
    print('缓存: {}'.format(path))
    print('大小: {:.0f} KB'.format(os.path.getsize(path) / 1024))
    print('=' * 78)
    print('行数: {}   列数: {}'.format(len(df), len(df.columns)))
    print('全部列: {}'.format(sorted(df.columns)))
    if isinstance(df.index, pd.DatetimeIndex) and len(df):
        print('时间范围: {}  ->  {}'.format(df.index.min(), df.index.max()))

    if day:
        d = pd.Timestamp(str(day))
        sel = df[(df.index >= d) & (df.index < d + pd.Timedelta(days=1))]
        print('\n--- {} 当天全部 {} 根 ---'.format(d.date(), len(sel)))
        show = sel if full else sel[[c for c in CORE_COLS if c in sel.columns]]
        with pd.option_context('display.width', 200, 'display.max_columns', 40,
                               'display.max_rows', 500):
            print(show.to_string())
        return df

    cols = df.columns if full else [c for c in CORE_COLS if c in df.columns]
    with pd.option_context('display.width', 200, 'display.max_columns', 40):
        print('\n--- 头 {} 行 ---'.format(rows))
        print(df[cols].head(rows).to_string())
        print('\n--- 尾 {} 行 ---'.format(rows))
        print(df[cols].tail(rows).to_string())
        num = df[cols].select_dtypes('number')
        if len(num.columns):
            print('\n--- 数值列统计 ---')
            print(num.describe().T[['count', 'mean', 'std', 'min', '50%', 'max']].to_string())

    if isinstance(df.index, pd.DatetimeIndex) and len(df):
        _describe_sessions(df.index)
    _describe_quality(df)
    _describe_dominant(df)
    return df


def main(argv=None):
    p = argparse.ArgumentParser(description='查看 spread_data/ 下缓存的行情 pickle')
    p.add_argument('name', nargs='?', help="缓存名 'PK88_5m' / 合约名 'PK88' / 完整路径")
    p.add_argument('freq', nargs='?', default=None, help="周期, 如 5m / 30m / 1d")
    p.add_argument('--list', action='store_true', help='列出所有缓存')
    p.add_argument('--rows', type=int, default=5, help='头尾各显示几行(默认 5)')
    p.add_argument('--day', default=None, help='只看某一天 YYYYMMDD')
    p.add_argument('--full', action='store_true', help='显示全部列')
    args = p.parse_args(argv)

    if args.list or not args.name:
        list_caches(args.name)
        return 0
    peek(args.name, args.freq, rows=args.rows, day=args.day, full=args.full)
    return 0


if __name__ == '__main__':
    sys.exit(main())

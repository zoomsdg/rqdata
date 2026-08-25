"""期货连续跨期价差(近月 vs 远月)滚动曲线工具.

用法:
    python cmp.py <variety> <start_date> <end_date> <gap> [--freq 1d]

说明:
    对区间 [start_date, end_date] 内的每一个交易日, 取该日所在自然月 M, 计算
    "下月合约" 与 "下月+gap 月合约" 的收盘价差, 随时间滚动拼成一条连续曲线.

    价差定义(与 spread.py 一致, 近月 - 远月):
        spread = 下月合约收盘价 - (下月+gap月)合约收盘价

示例:
    # 每个月取 (下月) 与 (下下月) 的价差, 两合约相差 1 个月.
    #   如 2026-01 月的交易日 -> RU2602 - RU2603
    python cmp.py ru 20260101 20260630 1

    # 两合约相差 2 个月.
    #   如 2026-01 月的交易日 -> RU2602 - RU2604
    python cmp.py ru 20260101 20260630 2

数据复用 spread.py 的米筐缓存逻辑(spread_data/), 图表保存到 charts/.
"""

import argparse
import calendar
import datetime as dt
import os
import sys

import matplotlib.pyplot as plt
import pandas as pd

from spread import PROJECT_DIR, _ensure_data, _slice


def _add_months(y: int, m: int, k: int):
    """Return (year, month) after adding k calendar months to (y, m)."""
    idx = y * 12 + (m - 1) + k
    return idx // 12, idx % 12 + 1


def _contract(variety: str, y: int, m: int) -> str:
    """RU + 2-digit year + 2-digit month, e.g. (RU, 2026, 2) -> RU2602."""
    return f'{variety.upper()}{y % 100:02d}{m:02d}'


def _month_iter(start: dt.date, end: dt.date):
    """Yield (year, month) for every calendar month touching [start, end]."""
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield y, m
        y, m = _add_months(y, m, 1)


def _month_bounds(y: int, m: int, start: dt.date, end: dt.date):
    """Date range of month (y, m) clipped to [start, end], as YYYYMMDD strings."""
    first = max(dt.date(y, m, 1), start)
    last = min(dt.date(y, m, calendar.monthrange(y, m)[1]), end)
    return first.strftime('%Y%m%d'), last.strftime('%Y%m%d')


def build_rolling_spread(variety: str, start: str, end: str, gap: int, freq: str):
    """Build the rolling near/far spread series, per-month leg map, and records.

    Returns (spread_series, segments, records) where segments is a list of
    (month_label, near_code, far_code, sub_series) and records is a per-bar
    DataFrame with columns: datetime, contract1, contract2, price1, price2, spread.
    """
    start_d = dt.datetime.strptime(start, '%Y%m%d').date()
    end_d = dt.datetime.strptime(end, '%Y%m%d').date()

    pieces = []
    segments = []
    rows = []
    for y, m in _month_iter(start_d, end_d):
        ny, nm = _add_months(y, m, 1)            # 下月
        fy, fm = _add_months(y, m, 1 + gap)      # 下月 + gap
        near_code = _contract(variety, ny, nm)
        far_code = _contract(variety, fy, fm)

        seg_start, seg_end = _month_bounds(y, m, start_d, end_d)
        try:
            df_near = _ensure_data(near_code, freq, seg_start, seg_end)
            df_far = _ensure_data(far_code, freq, seg_start, seg_end)
        except Exception as e:
            print(f'[skip] {y}-{m:02d}  {near_code}-{far_code}  数据缺失: {e}')
            continue

        s_near = _slice(df_near['close'], seg_start, seg_end)
        s_far = _slice(df_far['close'], seg_start, seg_end)
        pair = pd.DataFrame({'price1': s_near, 'price2': s_far}).dropna()
        if pair.empty:
            print(f'[skip] {y}-{m:02d}  {near_code}-{far_code}  无重叠数据')
            continue
        pair['spread'] = pair['price1'] - pair['price2']

        for ts, r in pair.iterrows():
            rows.append({
                'datetime': ts,
                'contract1': near_code,
                'contract2': far_code,
                'price1': r['price1'],
                'price2': r['price2'],
                'spread': r['spread'],
            })

        seg = pair['spread']
        print(f'[ok]   {y}-{m:02d}  {near_code} - {far_code}  '
              f'rows={len(seg)}  mean={seg.mean():.2f}')
        pieces.append(seg)
        segments.append((f'{y}-{m:02d}', near_code, far_code, seg))

    records = pd.DataFrame(
        rows, columns=['datetime', 'contract1', 'contract2',
                       'price1', 'price2', 'spread'])
    if not pieces:
        return pd.Series(dtype=float), segments, records

    spread = pd.concat(pieces).sort_index()
    spread = spread[~spread.index.duplicated(keep='first')]
    records = records.sort_values('datetime').drop_duplicates(
        'datetime', keep='first').reset_index(drop=True)
    return spread, segments, records


def parse_args(argv):
    p = argparse.ArgumentParser(
        description='Plot rolling calendar spread: (next-month) - (next-month+gap)')
    p.add_argument('variety', help='variety code, e.g. ru')
    p.add_argument('start_date', help='YYYYMMDD')
    p.add_argument('end_date', help='YYYYMMDD')
    p.add_argument('gap', type=int, help='months between the two legs, e.g. 1 or 2')
    p.add_argument('--freq', default='1d',
                   help="bar frequency, e.g. '1d' (default), '10m', '30m'")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    variety = args.variety.upper()
    start = args.start_date
    end = args.end_date
    gap = args.gap
    if gap < 1:
        print('gap 必须 >= 1')
        return 2

    spread, segments, records = build_rolling_spread(variety, start, end, gap, args.freq)
    if spread.empty:
        print('No data in the requested range.')
        return 1

    print(f'\nRolling spread  {variety}  下月 - (下月+{gap})  ({args.freq})  '
          f'{spread.index.min().date()} -> {spread.index.max().date()}  rows={len(spread)}')
    print(f'  min={spread.min():.2f}  max={spread.max():.2f}  '
          f'mean={spread.mean():.2f}  last={spread.iloc[-1]:.2f}')

    # Export the underlying per-bar data used in the chart.
    data_out_dir = os.path.join(PROJECT_DIR, 'cmp_data')
    os.makedirs(data_out_dir, exist_ok=True)
    csv_name = f'cmp_{variety}_gap{gap}_{args.freq}_{start}_{end}.csv'
    csv_path = os.path.join(data_out_dir, csv_name)
    records.to_csv(csv_path, index=False, encoding='utf-8-sig')
    print(f'[csv]   {csv_path}  rows={len(records)}')

    fig, ax = plt.subplots(figsize=(12, 6))
    ax.plot(spread.index, spread.values, color='tab:green',
            label=f'{variety} next - (next+{gap})')
    ax.axhline(0, color='gray', linestyle='--', alpha=0.5)

    # Mark each month roll with a faint vertical line + active leg pair label.
    ymin = spread.min()
    for label, near_code, far_code, seg in segments:
        x0 = seg.index.min()
        ax.axvline(x0, color='gray', linestyle=':', alpha=0.3)
        ax.annotate(f'{near_code}-{far_code}', xy=(x0, ymin),
                    xytext=(2, 2), textcoords='offset points',
                    rotation=90, fontsize=7, color='gray',
                    va='bottom', ha='left')

    ax.set_title(f'{variety} rolling calendar spread  '
                 f'(next month) - (next month + {gap})  ({start} -> {end})')
    ax.set_ylabel('spread (near - far)')
    ax.legend(loc='upper right')
    ax.grid(True, alpha=0.3)
    plt.tight_layout()

    charts_dir = os.path.join(PROJECT_DIR, 'charts')
    os.makedirs(charts_dir, exist_ok=True)
    filename = f'cmp_{variety}_gap{gap}_{args.freq}_{start}_{end}.png'
    save_path = os.path.join(charts_dir, filename)
    plt.savefig(save_path, dpi=150, bbox_inches='tight')
    print(f'[saved] {save_path}')

    plt.show()
    return 0


if __name__ == '__main__':
    sys.exit(main())

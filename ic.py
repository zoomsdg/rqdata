"""强弱分的预测力检验(Rank IC + 分层收益).

回答一个问题: 今天算出来的板块强弱, 对未来到底有没有预测力? 是顺着做还是反着做?

用法:
    python ic.py --sector 有色 20260401 20260920 --freq 30m --window 3d
    python ic.py cu al zn ni pb sn 20260401 20260920 --freq 1d --window 5
    python ic.py --sector 焦煤钢矿 20260101 20260920 --freq 30m --window 3d --horizons 1,4,8,16

核心指标:
    Rank IC   每个截面的"强弱分排名"与"未来收益排名"的 Spearman 相关。
              >0 强者恒强(顺做); <0 反转(反做); ~0 没有预测力(别做)。
    IC_IR     IC 均值 / IC 标准差, 类似夏普。|IC_IR| < 0.3 基本不值得交易。
    t 值      IC 均值的 t 统计量, |t| < 2 说明这点相关性可能只是噪声。
    TopBot    每个截面做多前 1/3、做空后 1/3 的等权组合收益(已对冲板块方向)。

防前视:
    信号在 t 根收盘算出, 默认到 t+1 根才建仓(--lag 1), 持有 h 根后平仓。
    直接用 t 根收盘价建仓是拿不到的, 那样算出来的 IC 会虚高。
"""

import argparse
import sys

import numpy as np
import pandas as pd

from strength import (
    COMPOSITE_WEIGHTS,
    _cross_normalize,
    build_parser as _strength_parser,
    filter_illiquid,
    load_panel,
    load_sector_map,
    normalize_freq,
    resolve_universe,
)


def _panel(feats, col):
    """把各标的的某个指标拼成 (时间 × 标的) 的宽表。"""
    return pd.DataFrame({c: f[col] for c, f in feats.items() if col in f.columns})


def score_series(feats, how='rank', weights=None):
    """算出每个时点的横截面强弱分, 返回 (时间 × 标的) 宽表。

    与 strength.composite 同一套逻辑, 只是一次性对所有时点做, 而不是只取最后一个截面。
    """
    weights = weights or COMPOSITE_WEIGHTS
    num = None
    den = None
    for col, w in weights.items():
        raw = _panel(feats, col)
        if raw.empty:
            continue
        # 逐行(每个时点)做横截面归一
        nz = raw.apply(lambda row: _cross_normalize(row, how), axis=1)
        contrib = nz * w
        valid = nz.notna() * w
        num = contrib if num is None else num.add(contrib, fill_value=0.0)
        den = valid if den is None else den.add(valid, fill_value=0.0)
    if num is None:
        raise SystemExit('没有可用于合成的指标列')
    return (num / den.replace(0, np.nan)) * 100


def forward_returns(bars, horizons, lag=1):
    """各标的的未来收益: t 时刻的信号 -> t+lag 建仓 -> t+lag+h 平仓。"""
    close = pd.DataFrame({c: b['close'] for c, b in bars.items() if 'close' in b.columns})
    out = {}
    for h in horizons:
        entry = close.shift(-lag)
        exit_ = close.shift(-lag - h)
        out[h] = (exit_ / entry - 1.0)
    return out, close


def _row_spearman(a, b):
    """逐行 Spearman 相关(两个同形状宽表), 返回每行一个值。"""
    ra = a.rank(axis=1)
    rb = b.rank(axis=1)
    ra = ra.where(a.notna() & b.notna())
    rb = rb.where(a.notna() & b.notna())
    ra = ra.sub(ra.mean(axis=1), axis=0)
    rb = rb.sub(rb.mean(axis=1), axis=0)
    num = (ra * rb).sum(axis=1)
    den = np.sqrt((ra ** 2).sum(axis=1) * (rb ** 2).sum(axis=1))
    ic = num / den.replace(0, np.nan)
    n_ok = (a.notna() & b.notna()).sum(axis=1)
    return ic.where(n_ok >= 3)          # 少于 3 个标的的截面没有意义


def top_bottom(score, fwd, frac=1 / 3.0):
    """每个截面做多强弱分前 frac、做空后 frac, 等权, 返回组合收益序列。"""
    rows = []
    for ts in score.index:
        s = score.loc[ts].dropna()
        r = fwd.loc[ts].reindex(s.index).dropna()
        s = s.reindex(r.index)
        n = len(s)
        if n < 3:
            rows.append(np.nan)
            continue
        k = max(1, int(round(n * frac)))
        order = s.sort_values(ascending=False)
        long_r = r[order.index[:k]].mean()
        short_r = r[order.index[-k:]].mean()
        rows.append(long_r - short_r)
    return pd.Series(rows, index=score.index)


def _newey_west_t(x, lag):
    """重叠样本的 t 值(Newey-West 修正)。

    h 根持有期的截面每根都取一次, 相邻样本共享 h-1 根的收益, 彼此高度相关。
    直接用 mean/(sd/sqrt(n)) 会把 t 值放大好几倍, 把噪声看成显著。
    """
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 5:
        return np.nan
    mu = x.mean()
    e = x - mu
    gamma0 = (e * e).sum() / n
    var = gamma0
    L = max(0, int(lag))
    for l in range(1, min(L, n - 1) + 1):
        gl = (e[l:] * e[:-l]).sum() / n
        var += 2.0 * (1.0 - l / (L + 1.0)) * gl
    if not np.isfinite(var) or var <= 0:
        return np.nan
    return mu / np.sqrt(var / n)


def analyse(feats, bars, horizons=(1, 2, 5, 10), lag=1, how='rank',
            step=1, frac=1 / 3.0):
    """主检验: 返回每个 horizon 的 IC 与多空组合统计。"""
    score = score_series(feats, how)
    fwds, close = forward_returns(bars, horizons, lag)

    idx = score.dropna(how='all').index
    if step > 1:
        idx = idx[::step]
    score = score.loc[idx]

    rows = []
    curves = {}
    for h in horizons:
        fwd = fwds[h].reindex(index=score.index, columns=score.columns)
        ic = _row_spearman(score, fwd).dropna()
        tb = top_bottom(score, fwd, frac).dropna()
        if len(ic) < 5:
            continue
        ic_mean, ic_sd = ic.mean(), ic.std(ddof=1)
        t_naive = ic_mean / (ic_sd / np.sqrt(len(ic))) if ic_sd > 0 else np.nan
        # 持有 h 根却每根取一次截面 -> 样本重叠, t 值必须做 Newey-West 修正
        t_nw = _newey_west_t(ic.to_numpy(), lag=max(1, h - 1) * max(1, step))
        # 非重叠采样的净值: 每 h 根才换一次仓, 才是真能执行的
        tb_ne = tb.iloc[::max(1, int(np.ceil(h / max(1, step))))]
        rows.append({
            'horizon': h,
            'N截面': len(ic),
            'IC均值': ic_mean,
            'IC_IR': ic_mean / ic_sd if ic_sd > 0 else np.nan,
            't朴素': t_naive,
            't修正': t_nw,
            '正IC占比': float((ic > 0).mean()),
            'TopBot均值': tb.mean(),
            'TopBot胜率': float((tb > 0).mean()),
            'N非重叠': len(tb_ne),
        })
        curves[h] = tb_ne
    return pd.DataFrame(rows).set_index('horizon'), curves, score


def verdict(stats):
    """把统计结果翻译成一句可执行的结论。"""
    lines = []
    for h, r in stats.iterrows():
        ic, t, ir = r['IC均值'], r['t修正'], r['IC_IR']
        if not np.isfinite(t) or abs(t) < 2:
            act = '无显著预测力 -> 这个周期上别用强弱分做方向'
        elif ic > 0:
            act = '顺做(多强空弱), TopBot 均值 {:+.3%}'.format(r['TopBot均值'])
        else:
            act = '反做(多弱空强), TopBot 均值 {:+.3%} (注意符号)'.format(r['TopBot均值'])
        strength_txt = ('弱' if abs(ir) < 0.15 else '中' if abs(ir) < 0.3 else '强')
        lines.append('  h={:<3} IC={:+.3f}  t={:+.2f}  IC_IR={:+.3f}({})  -> {}'
                     .format(h, ic, t, ir, strength_txt, act))
    return '\n'.join(lines)


def build_parser():
    p = argparse.ArgumentParser(
        description='强弱分预测力检验(Rank IC + 分层收益)',
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('args', nargs='*', help='<品种或合约> ... <start_date> [end_date]')
    p.add_argument('--sector', default=None, help='按板块取标的')
    p.add_argument('--freq', default='30m', help='K 线周期(默认 30m)')
    p.add_argument('--window', default='3d', help='强弱分的回看窗口(默认 3d)')
    p.add_argument('--session', choices=['all', 'day'], default='all')
    p.add_argument('--norm', choices=['rank', 'z'], default='rank')
    p.add_argument('--horizons', default=None,
                   help='未来多少根 bar, 逗号分隔; 默认按周期自动给一组')
    p.add_argument('--lag', type=int, default=1,
                   help='信号出来后隔几根才建仓(默认 1, 防前视; 设 0 会让 IC 虚高)')
    p.add_argument('--step', type=int, default=1, help='每隔几根取一个截面(默认 1)')
    p.add_argument('--frac', type=float, default=1 / 3.0, help='多空各取前/后多少比例(默认 1/3)')
    p.add_argument('--dominant', default='88')
    p.add_argument('--vol-lookback', type=int, default=20)
    p.add_argument('--min-liq', type=float, default=0.01)
    p.add_argument('--no-adjust', action='store_true')
    return p


def main(argv=None):
    import re
    args = build_parser().parse_args(argv)

    rest = list(args.args)
    dates = [t for t in rest if re.fullmatch(r'\d{8}', t)]
    tokens = [t for t in rest if not re.fullmatch(r'\d{8}', t)]
    if not dates:
        raise SystemExit('缺少 start_date(YYYYMMDD)')
    start = dates[0]
    end = dates[1] if len(dates) > 1 else pd.Timestamp.today().strftime('%Y%m%d')

    if args.sector:
        sectors = load_sector_map()
        if args.sector not in sectors:
            raise SystemExit('未知板块 {}; 可用: {}'.format(args.sector, ' '.join(sorted(sectors))))
        tokens = sectors[args.sector] + tokens
        tag = args.sector
    else:
        tag = '-'.join(t.upper() for t in tokens[:6])
    if not tokens:
        raise SystemExit('至少给两个品种, 或用 --sector')

    freq = normalize_freq(args.freq)
    codes, _ = resolve_universe(tokens, args.dominant, start, end, args.window, freq,
                                use_map=False)
    if args.horizons:
        horizons = [int(x) for x in args.horizons.split(',') if x.strip()]
    elif freq.endswith('m'):
        horizons = [1, 2, 4, 8, 16]
    else:
        horizons = [1, 2, 3, 5, 10]

    print('[plan] {} 个标的  freq={}  window={}  区间 {} -> {}'.format(
        len(codes), freq, args.window, start, end))
    feats, bars, failed, windows = load_panel(
        codes, freq, start, end, args.window, args.vol_lookback,
        adjust=not args.no_adjust, session=args.session)
    if len(feats) < 3:
        raise SystemExit('可用标的少于 3 个, 横截面检验没有意义')
    feats, bars, dropped = filter_illiquid(feats, bars, windows, args.min_liq)

    stats, curves, score = analyse(feats, bars, horizons, args.lag,
                                   args.norm, args.step, args.frac)
    if stats.empty:
        raise SystemExit('样本太少, 无法检验')

    print('\n' + '=' * 84)
    print('强弱分预测力检验  {}   freq={}  window={}  lag={} 根'.format(
        tag, freq, args.window, args.lag))
    print('标的: {}'.format(' '.join(sorted(feats))))
    print('=' * 84)
    with pd.option_context('display.width', 200, 'display.max_columns', 20):
        show = stats.copy()
        for c in ['IC均值', 'IC_IR', 't朴素', 't修正']:
            show[c] = show[c].round(4)
        for c in ['正IC占比', 'TopBot胜率']:
            show[c] = (show[c] * 100).round(1)
        show['TopBot均值'] = (show['TopBot均值'] * 100).round(4)
        show = show.rename(columns={'正IC占比': '正IC%', 'TopBot胜率': 'TopBot胜率%',
                                    'TopBot均值': 'TopBot均值%'})
        print(show.to_string())

    print('\n--- 结论 ---')
    print(verdict(stats))

    best = stats['t修正'].abs().idxmax()
    br = stats.loc[best]
    print('\n最显著的周期是 h={} 根 (修正 t={:+.2f}, 朴素 t={:+.2f})。'.format(
        best, br['t修正'], br['t朴素']))
    if abs(br['t修正']) < 2:
        print('但全部周期的修正 |t| 都 < 2 —— 这个板块/周期上的强弱分没有统计上站得住的预测力,')
        print('昨天排第一今天垫底属于正常波动, 不要拿单个截面的排名直接下单。')
    elif br['IC均值'] < 0:
        print('IC 显著为负 = 横截面反转: 强弱分要**反着用**(多最弱/空最强),')
        print('或者把它当作"谁超买了"的指标, 而不是"谁会继续强"。')
    else:
        print('IC 显著为正 = 强者恒强, 可以顺着做, 但仍要看 TopBot 均值能否覆盖成本。')

    cum = pd.DataFrame({'h={}'.format(h): (1 + c).cumprod() for h, c in curves.items()})
    if not cum.empty:
        print('\n--- 多空组合(多前1/3 空后1/3)累计净值, 未扣成本 ---')
        print(cum.iloc[[0, len(cum) // 4, len(cum) // 2, 3 * len(cum) // 4, -1]].round(4).to_string())
    return 0


if __name__ == '__main__':
    sys.exit(main())

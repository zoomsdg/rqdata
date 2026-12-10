"""强弱榜历史回放: 把"每天某个时刻运行一次 strength.py 命令"的结果逐日积累到 Excel, 供回测.

不用等定时任务慢慢攒: 给定日期区间, 对每个交易日模拟"在 TIME 那一刻运行 COMMAND",
取最强两个 / 最弱两个(与 strength_mail.py 邮件里的一致), 每天一行追加进 Excel。

用法:
    python strength_backtest.py 20261101 20261210
    python strength_backtest.py 20261101 20261210 --time 16:00
    python strength_backtest.py 20261101 20261210 --command "python strength.py --sector 有色 20260901 --freq 10m --window 3d"
    python strength_backtest.py 20261101 20261210 --out strength_data/my_test.xlsx
    不给日期区间 = 只跑今天(今天须是交易日, 且已过 --time)。

没有未来函数:
    strength.py 读行情的唯一入口是 _ensure_data。这里把它包一层, 每个回放日只返回
    时间戳 <= 该日 TIME 的 bar(米筐分钟 bar 时间戳是 bar 结束时间, <= TIME 即 TIME 时已收完)。
    之后的一切 —— 换主力合约、换月回补、低流动性剔除、指标、截面对齐、自身历史分位 ——
    都只看得到截止时刻以前的数据, 与当时真的运行一次完全相同。
    行情只从米筐下载一次(到区间最后一天), 之后每天在内存里截断复用。
    TIME 请选在非交易时段(如 16:00 / 08:00), 否则截止时刻那根 bar 可能还没走完。

Excel 列:
    品种1 品种2 品种-2 品种-1   最强两个(强->弱)与最弱两个(仍按强->弱, 品种-1 最弱), 与邮件主题相同
    发送时间                    模拟运行时刻, 如 20261210 16:00
    命令                        【python strength.py ...】
    截面时间                    榜单实际所在的 bar(结束时间), 如 20261210 15:00
    合约1 合约2 合约-2 合约-1   当时的实际主力合约(XX88 换成当时 dominant_id), 回测算收益用
    强弱分1 强弱分2 强弱分-2 强弱分-1
同一 (发送时间, 命令) 已存在的行不会重复追加, 区间可以重复跑、分段跑。
"""

import argparse
import contextlib
import datetime as dt
import io
import os
import re
import shlex
import sys

import pandas as pd

# ============================ 配置区(按需修改, 命令行参数可覆盖) ============================

COMMAND = 'python strength.py --sector 化工 20260901 --freq 10m --window 3d'
TIME = '16:00'                  # 每天模拟运行的时刻, 须在非交易时段
OUT_XLSX = None                 # None = strength_data/backtest_<板块>_<HHMM>.xlsx
TOP_N = 2                       # 最强/最弱各取几个(与 strength_mail.TOP_N 一致)

# =========================================================================================

import strength as S                                    # noqa: E402
from strength_mail import display_names, trading_dates  # noqa: E402

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))


# ------------------------------------------------------------ 截断取数 ----

class CutoffData:
    """替换 strength._ensure_data: 每个合约只下载一次, 之后按截止时刻截断返回。"""

    def __init__(self, orig, last_day):
        self.orig = orig
        self.last_day = last_day        # 下载到的最后一天(YYYYMMDD)
        self.cutoff = None              # 当前回放的截止时刻
        self.cache = {}

    def __call__(self, code, freq, start, end):
        key = (str(code).upper(), freq)
        if key not in self.cache:
            try:
                self.cache[key] = self.orig(code, freq, start, max(end, self.last_day))
            except Exception as e:      # 失败也缓存, 免得每天重试
                self.cache[key] = e
        raw = self.cache[key]
        if isinstance(raw, Exception):
            raise raw
        return raw[raw.index <= self.cutoff]


# ------------------------------------------------------------ 单日回放 ----

def parse_command(cmd):
    """'python strength.py --sector 化工 20260901 ...' -> strength.py 的 argparse 结果。"""
    toks = shlex.split(cmd, posix=True)
    while toks and (os.path.basename(toks[0]).lower().startswith('python')
                    or os.path.basename(toks[0]).lower() == 'strength.py'):
        toks.pop(0)
    args = S.build_parser().parse_args(toks)
    if args.pillar:
        raise SystemExit('只支持强弱榜命令, 不支持 --pillar 大K线预警')
    if args.asof:
        raise SystemExit('命令里不要写 --asof, 截面时刻由 --time 决定')
    dates = [t for t in args.args if re.fullmatch(r'\d{8}', t)]
    if not dates:
        raise SystemExit('命令缺少 start_date')
    if len(dates) > 1:
        raise SystemExit('命令里不要写 end_date, 每个回放日的截止时刻由日期 + --time 决定')
    tokens = [t for t in args.args if not re.fullmatch(r'\d{8}', t)]
    if args.sector:
        sectors = S.load_sector_map()
        if args.sector not in sectors:
            raise SystemExit('未知板块 {}'.format(args.sector))
        tokens = sectors[args.sector] + tokens
    if not tokens:
        raise SystemExit('命令里没有品种')
    return args, dates[0], tokens


def _contract_at(bars, code):
    """XX88 -> 截面时刻的实际主力合约; 具体合约原样返回。"""
    b = bars.get(code)
    if b is not None and not b.empty and 'dominant_id' in b.columns:
        did = b['dominant_id'].dropna()
        if not did.empty:
            return str(did.iloc[-1]).upper()
    return code


def replay_day(args, start, tokens, day):
    """模拟在 day 当天(截止时刻已由 CutoffData 设好)运行一次命令, 返回 (rep, bars)。"""
    end = day.strftime('%Y%m%d')
    freq = S.normalize_freq(args.freq)
    codes, _ = S.resolve_universe(
        tokens, args.dominant, start, end, args.window, freq,
        use_map=args.dominant_map and not args.no_adjust,
        rule=args.dominant_rule, rank=args.dominant_rank)
    if args.limit and len(codes) > args.limit:
        codes = codes[:args.limit]
    feats, bars, failed, windows = S.load_panel(
        codes, freq, start, end, args.window, args.vol_lookback,
        adjust=not args.no_adjust, session=args.session)
    if not feats:
        raise RuntimeError('没有任何标的取到数据: {}'.format(failed[:3]))
    feats, bars, _ = S.filter_illiquid(feats, bars, windows, args.min_liq)
    if not feats:
        raise RuntimeError('剔除低流动性标的后已无可比标的')
    rep, _, _, _ = S.build_report(feats, None, args.norm)
    return rep.sort_values('强弱分', ascending=False), bars


def make_row(rep, bars, cmd, run_ts):
    if len(rep) < 2:
        raise RuntimeError('有效标的不足 2 个')
    n = min(TOP_N, len(rep) // 2) or 1
    codes = list(rep.index)
    names = display_names(codes)
    pick = list(range(n)) + list(range(len(codes) - n, len(codes)))
    labels = ['{}'.format(i + 1) for i in range(n)] + ['-{}'.format(n - i) for i in range(n)]
    row = {}
    for lab, i in zip(labels, pick):
        row['品种' + lab] = names[i]
    row['发送时间'] = run_ts.strftime('%Y%m%d %H:%M')
    row['命令'] = '【{}】'.format(cmd)
    asof = pd.to_datetime(rep['asof'], errors='coerce').max()
    row['截面时间'] = asof.strftime('%Y%m%d %H:%M') if pd.notna(asof) else ''
    for lab, i in zip(labels, pick):
        row['合约' + lab] = _contract_at(bars, codes[i])
    for lab, i in zip(labels, pick):
        row['强弱分' + lab] = float(rep['强弱分'].iloc[i])
    return row


# ------------------------------------------------------------ Excel ----

def append_rows(path, rows):
    """追加到 Excel; (发送时间, 命令) 已存在的行跳过。返回实际新增行数。"""
    new = pd.DataFrame(rows)
    if os.path.exists(path):
        old = pd.read_excel(path, dtype={'发送时间': str, '截面时间': str})
        seen = set(zip(old['发送时间'].astype(str), old['命令'].astype(str)))
        new = new[[(t, c) not in seen for t, c in zip(new['发送时间'], new['命令'])]]
        out = pd.concat([old, new], ignore_index=True)
    else:
        out = new
    out = out.sort_values(['命令', '发送时间'], kind='stable')
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with pd.ExcelWriter(path, engine='openpyxl') as w:
        out.to_excel(w, index=False, sheet_name='强弱榜')
        ws = w.sheets['强弱榜']
        for col in ws.columns:
            width = max(len(str(c.value or '')) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(8, width * 1.3), 80)
        ws.freeze_panes = 'A2'
    return len(new)


# ------------------------------------------------------------ 主流程 ----

def _days_between(d0, d1):
    days = []
    for y in range(d0.year, d1.year + 1):
        cal = trading_dates(y)
        if cal is None:
            print('[calendar] {} 年无交易日历, 只按周末判断'.format(y))
            cal = [d0 + dt.timedelta(days=i) for i in range((d1 - d0).days + 1)]
            cal = [d for d in cal if d.weekday() < 5 and d.year == y]
        days += [d for d in cal if d0 <= d <= d1]
    return sorted(set(days))


def main(argv=None):
    p = argparse.ArgumentParser(description='强弱榜历史回放, 结果逐日追加到 Excel')
    p.add_argument('dates', nargs='*', help='回放区间 YYYYMMDD [YYYYMMDD], 不给 = 今天')
    p.add_argument('--command', default=COMMAND, help='strength.py 命令(不要写 end_date/--asof)')
    p.add_argument('--time', default=TIME, help='每天模拟运行的时刻 HH:MM, 默认 {}'.format(TIME))
    p.add_argument('--out', default=OUT_XLSX, help='输出 Excel 路径')
    p.add_argument('-v', '--verbose', action='store_true', help='显示 strength.py 的全部输出')
    a = p.parse_args(argv)

    if not re.fullmatch(r'\d{1,2}:\d{2}', a.time):
        raise SystemExit('--time 格式为 HH:MM, 收到 {}'.format(a.time))
    hh, mm = (int(x) for x in a.time.split(':'))
    run_t = dt.time(hh, mm)
    if dt.time(9, 0) <= run_t < dt.time(15, 0) or run_t >= dt.time(21, 0) or run_t < dt.time(2, 30):
        print('[warn] {} 处在交易时段内, 截止时刻那根 bar 可能尚未走完'.format(a.time))

    today = dt.date.today()
    ds = [dt.datetime.strptime(x, '%Y%m%d').date() for x in a.dates]
    d0 = ds[0] if ds else today
    d1 = ds[1] if len(ds) > 1 else (d0 if ds else today)
    args, start, tokens = parse_command(a.command)
    if d0 < dt.datetime.strptime(start, '%Y%m%d').date():
        raise SystemExit('回放起点 {} 早于命令的 start_date {}'.format(d0, start))

    # 截止时刻晚于现在的日子没法回放(数据还没出来)
    now = dt.datetime.now()
    days = [d for d in _days_between(d0, d1) if dt.datetime.combine(d, run_t) <= now]
    if not days:
        raise SystemExit('区间内没有可回放的交易日(须为交易日且 {} 已过)'.format(a.time))

    tag = args.sector or '-'.join(t.upper() for t in tokens[:6])
    out = a.out or os.path.join(S.OUT_DIR, 'backtest_{}_{}.xlsx'.format(tag, a.time.replace(':', '')))
    print('[plan] 命令: {}'.format(a.command))
    print('[plan] 回放 {} 个交易日 {} -> {}, 每天 {}  ->  {}'.format(
        len(days), days[0], days[-1], a.time, out))

    data = CutoffData(S._ensure_data, days[-1].strftime('%Y%m%d'))
    S._ensure_data = data
    rows = []
    for d in days:
        run_ts = dt.datetime.combine(d, run_t)
        data.cutoff = pd.Timestamp(run_ts)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(sys.stdout if a.verbose else buf):
                rep, bars = replay_day(args, start, tokens, d)
            row = make_row(rep, bars, a.command, run_ts)
        except (Exception, SystemExit) as e:
            print('[fail] {} {}'.format(run_ts.strftime('%Y%m%d %H:%M'), e))
            if not a.verbose:
                print('       ' + '\n       '.join(buf.getvalue().strip().splitlines()[-5:]))
            continue
        rows.append(row)
        print('[ok]   {}  截面 {}  {}'.format(
            row['发送时间'], row['截面时间'],
            ' '.join(str(v) for k, v in row.items() if k.startswith('品种'))))

    if not rows:
        raise SystemExit('没有成功回放的日子')
    added = append_rows(out, rows)
    print('[excel] {} 新增 {} 行(跳过已有 {} 行)'.format(out, added, len(rows) - added))
    return 0


if __name__ == '__main__':
    sys.exit(main())

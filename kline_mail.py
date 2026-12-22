"""EB/PX/BZ 监控。默认检查一次并预览，--send 发送，--loop 60 每60秒检查。
示例 python kline_mail.py --rule "period=1h ma10<ma20N diff<0 macd<0"
N 表示上一根不满足、最新已收盘一根满足。macd 为柱体，diff 为快慢 EMA 之差。
同一行条件全部满足才触发，各行独立。状态条件每根新K线都可触发一次。
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys
import time

import pandas as pd

sys.path.append(str(Path(__file__).resolve().parent.parent / "rcdata"))
from spread import DATA_DIR, PROJECT_DIR, _ensure_data, normalize_freq, _download

# ==================== 配置区 ====================
# 仅用于本项目的 K 线提醒，多个邮箱用英文逗号分隔。留空沿用共享 MAIL_TO。
KLINE_MAIL_TO = "ywang33@qq.com,1296587764@qq.com"
SYMBOLS = ("EB88", "PX88", "BZ88","EG88","MA88","MA2703")
# 每组两个字符串：规则、用户附言。无附言请保留 ""。
# diff<0 表示当前在零轴下方，diff<0N 表示最新一根刚下穿零轴。
RULES = [
    # "period=30m k>dN diff>0", "K 上穿 D，DIFF 为正",
    # "period=2h j<d ma5<ma60", "J 在 D 下方，短均线低于长均线",
    "period=30mn ma5<ma60 ma10<ma20 macd<0", "30分钟 卖1点出现 观察",
    "period=30mn ma5>ma60 ma10>ma20 macd>0", "30分钟 买1点出现 观察",

"period=1hn ma5<ma60 ma10<ma20 macd<0", "60分钟 卖1点出现 观察",
"period=1hn ma5>ma60 ma10>ma20 macd>0", "60分钟 买1点出现 观察",

"period=2hn ma5<ma60 ma10<ma20 macd<0", "2小时 卖1点出现",
"period=2hn ma5<ma60 ma10<ma20 macd<0 diff<0", "2小时 卖2点出现",

"period=2hn ma5>ma60 ma10>ma20 macd>0 diff<0", "2小时 买1出现",
"period=2hn ma5>ma60 ma10>ma20 macd>0 diff>0", "2小时 买2点出现",

# "period=1d macd<0n", "日线 卖1出现",
# "period=1d ma5<ma60 ma10<ma20 macd<0", "日线 卖2点出现",

"period=1dn k<d ma5<ma20 ma10<ma20", "日线 卖1出现",
"period=1dn ma5<ma60 ma10<ma20 macd<0", "日线 卖2点出现",


"period=1dn macd>0", "日线 买1出现",
"period=1dn ma5>ma60 ma10>ma20 macd>0", "日线 买2点出现",


"period=1w macd>0n", "周线 买2出现",
"period=1w k>dn", "周线 买1点出现",

"period=1w k<dn", "周线 卖1出现",
"period=1w macd<0n", "周线 卖2点出现",

#"period=2h ma5>ma60 ma10>ma20 macd", "2小时 买1点出现 必须减仓或清仓",

 #   "period=1d ma5<ma60 macd<0N", "",
 #   "period=60m ma10>ma20N diff>0 macd>0", "",
 #   "period=2h ma5<ma60 ma10<ma20 diff<0 macd<0N", "",
]
FAST, SLOW, SIGNAL = 34, 55, 13 #12, 26, 9
KDJ_PERIOD, K_SMOOTH, D_SMOOTH = 9, 3, 3
# ==============================================
DATA = Path(DATA_DIR)
STATE = Path(PROJECT_DIR) / "kline_sent.json"
BASE = "30m"
DAY = ("09:30", "10:00", "10:15", "11:00", "11:30", "14:00", "14:30", "15:00")
NIGHT = ("21:30", "22:00", "22:30", "23:00")
COND = re.compile(r"(ma[1-9]\d*|diff|macd|[kdj])([<>])(ma[1-9]\d*|0|[kdj])(n?)")
KDJ = {"k", "d", "j"}


def parse_rule(text):
    parts = re.sub(r"\s*([=<>])\s*", r"\1", text.strip().lower()).split()
    if len(parts) < 2 or not parts[0].startswith("period="):
        raise ValueError(f"需要 period=周期 和至少一个条件: {text}")
    period_text = parts[0].split("=", 1)[1]
    overall_now = period_text.endswith("n")
    if overall_now:
        period_text = period_text[:-1]
    freq = normalize_freq(period_text)
    if freq not in ("1d", "1w") and not (freq.endswith("m") and 30 <= int(freq[:-1]) < 1440
                              and int(freq[:-1]) % 30 == 0):
        raise ValueError("周期须为30分钟的整数倍（小于一天）、1d或1w")
    conditions = []
    for token in parts[1:]:
        m = COND.fullmatch(token)
        if not m or not (
            (m[1] in KDJ and m[3] in KDJ and m[1] != m[3])
            or (m[1] in ("diff", "macd") and m[3] == "0")
            or (m[1].startswith("ma") and m[1] != "macd" and m[3].startswith("ma"))
        ):
            raise ValueError(f"无效条件: {token}")
        conditions.append(m.groups())
    return freq, conditions, overall_now


def timestamps(day, times):
    return [day + pd.Timedelta(t + ":00") for t in times]


def schedule(now, offline=False):
    path = DATA / "trading_dates.csv"
    days = pd.DatetimeIndex(pd.read_csv(path, parse_dates=["date"])["date"]).sort_values() if path.exists() else pd.DatetimeIndex([])
    today = now.normalize()
    if not offline and (days.empty or today > days.max() or today < days.min()):
        import strength_mail
        strength_mail.CALENDAR_CSV = str(path)
        strength_mail.LOG_FILE = str(Path(PROJECT_DIR) / "kline_mail.log")
        days = pd.DatetimeIndex(strength_mail.trading_dates(now.year) or [])
    if days.empty:
        raise ValueError("交易日历不可用")
    if today not in days:
        if today > days.max() or today < days.min():
            raise ValueError("请更新 spread_data/trading_dates.csv")
        return None, None
    ends = timestamps(today, DAY)
    later = days[days > today]
    nxt = later[0] if len(later) else None
    if nxt is not None and nxt == today + pd.offsets.BDay():
        ends += timestamps(today, NIGHT)
    return max((t for t in ends if t <= now), default=None), nxt


def fetch(code, expected, nxt, offline):
    path = DATA / f"{code}_{BASE}.pickle"
    start = (expected - pd.Timedelta(days=150)).strftime("%Y%m%d")
    end = expected.strftime("%Y%m%d")
    df = pd.read_pickle(path) if path.exists() else None
    if not offline and (df is None or expected not in df.index or df.index.min() > pd.Timestamp(start) + pd.Timedelta(days=7)):
        df = _ensure_data(code, BASE, start, end)
        # 夜盘属于下一交易日。按今天请求未覆盖时，单独取下一交易日。
        if expected.hour >= 21 and expected not in df.index and nxt is not None:
            date = nxt.strftime("%Y%m%d")
            tail = _download(code, BASE, date, date)
            if tail is not None and not tail.empty:
                df = pd.concat([df, tail])
                df = df[~df.index.duplicated(keep="last")].sort_index()
                df.to_pickle(path)
    if df is None or expected not in df.index:
        raise ValueError(f"缺少 {expected} 行情，跳过旧信号")
    # 150 天只用于检查缓存覆盖。EMA 必须沿用全部可用历史，避免滚动截断改变零轴穿越。
    df = df.loc[df.index <= expected].dropna(subset=["close"]).sort_index()
    if "dominant_id" not in df:
        df = df.assign(dominant_id=code)
    return df


def bars(df, freq):
    # 缓存可能包含下载时刻的盘中快照，只保留交易时段的正式收盘点。
    df = df[df.index.strftime("%H:%M:%S").isin([t + ":00" for t in DAY + NIGHT])]
    if freq == BASE:
        return df
    # 日线按交易日合并。分钟线按时钟向上取整，日盘、夜盘分开。
    ts = df.index
    day = pd.to_datetime(df.trading_date).dt.normalize()
    if freq == "1d":
        key = day
        finish = day + pd.Timedelta(hours=15)
    elif freq == "1w":
        # 自然周按周一至周日划分，trading_date 决定夜盘归属的交易周。
        key = day.dt.to_period("W-SUN")
        finish = ts
    else:
        unit = freq[:-1] + "min"
        night = ts.hour >= 21
        key = [ts.normalize(), night, ts.ceil(unit)]
        # 用已知时段推算桶内最后一根，午休、尾盘短K也能按时结束。
        slots = pd.DatetimeIndex(timestamps(pd.Timestamp("2000-01-01"), DAY + NIGHT))
        last = {}
        for t in slots:
            last[(t.hour >= 21, t.ceil(unit))] = t
        base = slots[0].normalize()
        mapping = {t.time(): last[(t.hour >= 21, t.ceil(unit))] - base for t in slots}
        finish = ts.normalize() + pd.to_timedelta([mapping[t] for t in ts.time])
    g = df.assign(stamp=ts, finish=finish).groupby(key, sort=True)
    out = g.agg({"open":"first", "high":"max", "low":"min", "close":"last",
                 "volume":"sum", "stamp":"last", "finish":"last", "dominant_id":"last"})
    if freq == "1w":
        return out.set_index("stamp").sort_index()
    return out[out.stamp == out.finish].set_index("stamp").sort_index()


def kdj(frame):
    """使用当前周期的最高、最低、收盘价。K、D 初始值均为 50。"""
    low = frame.low.rolling(KDJ_PERIOD).min()
    high = frame.high.rolling(KDJ_PERIOD).max()
    span = high - low
    rsv = ((frame.close - low) * 100 / span.mask(span == 0)).mask(span == 0, 50.)
    k = d = 50.
    rows = []
    for value in rsv:
        if pd.isna(value):
            rows.append((float("nan"),) * 3)
            continue
        k += (value - k) / K_SMOOTH
        d += (k - d) / D_SMOOTH
        rows.append((k, d, 3 * k - 2 * d))
    return pd.DataFrame(rows, index=frame.index, columns=["k", "d", "j"])


def indicators(frame, conditions):
    close = frame.close
    diff = close.ewm(span=FAST, adjust=False).mean() - close.ewm(span=SLOW, adjust=False).mean()
    values = {"diff": diff, "macd": 2 * (diff - diff.ewm(span=SIGNAL, adjust=False).mean()),
              "0": pd.Series(0., index=close.index)}
    if any(left in KDJ for left, _, _, _ in conditions):
        values.update(kdj(frame).items())
    for left, _, right, _ in conditions:
        for name in (left, right):
            if name not in values:
                values[name] = close.rolling(int(name[2:])).mean()
    return values


def matches(values, conditions, overall_now=False):
    overall = pd.Series(True, index=values[conditions[0][0]].index)
    for left, op, right, now in conditions:
        delta = (values[left] - values[right]) * (1 if op == ">" else -1)
        condition = delta > 0
        overall &= condition
        if now and (len(delta) < 2 or not condition.iloc[-1] or condition.iloc[-2]):
            return False
    if not overall_now:
        return bool(overall.iloc[-1])
    return len(overall) >= 2 and bool(overall.iloc[-1]) and not bool(overall.iloc[-2])


def configured_rules(items):
    if not items or len(items) % 2:
        raise ValueError('RULES 需要成对填写规则和附言，无附言请写 ""')
    return [(text, note, parse_rule(text)) for text, note in zip(items[::2], items[1::2])]


def send_kline_email(title, body):
    # 单独加载发信模块，避免修改同一进程中其他调用方的收件人和日志路径。
    spec = importlib.util.find_spec("strength_mail")
    mailer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mailer)
    mailer.LOG_FILE = str(Path(PROJECT_DIR) / "kline_mail.log")
    if KLINE_MAIL_TO.strip():
        recipients = [a.strip() for a in KLINE_MAIL_TO.split(",") if a.strip()]
        if not recipients:
            raise ValueError("KLINE_MAIL_TO 未包含收件邮箱")

        def mail_config():
            return (mailer.require("SMTP_USER", "发件邮箱"),
                    mailer.require("SMTP_TOKEN", "邮箱 SMTP 授权码"), recipients)

        mailer.mail_config = mail_config
    return mailer.send_email(title, body)


def check(args, rules):
    now = pd.Timestamp.now("Asia/Shanghai").tz_localize(None)
    expected, nxt = schedule(now, args.offline)
    if expected is None:
        print("非交易日或尚无当日收盘K线")
        return True
    sent = json.loads(STATE.read_text(encoding="utf8")) if STATE.exists() else {}
    pending = {}
    ok = True
    for code in SYMBOLS:
        try:
            df = fetch(code, expected, nxt, args.offline)
            if df.empty or df.index[-1] != expected:
                raise ValueError("最新收盘价不可用")
            frames = {}
            for text, note, (freq, conds, overall_now) in rules:
                if freq not in frames:
                    frames[freq] = bars(df, freq)
                frame = frames[freq]
                if freq == "1w" and not frame.empty:
                    # 自然周必须结束后才检测。周一至周日为一周，
                    # 因而周一开始检测上一完整周。
                    week_end = frame.index.to_period("W-SUN").end_time.date
                    frame = frame[week_end <= now.date()]
                if frame.empty or (freq != "1w" and frame.index[-1].date() != now.date()):
                    continue
                stamp = str(frame.index[-1])
                vals = indicators(frame, conds)
                key = f"{code} {freq} {conds}"
                hit = matches(vals, conds, overall_now)
                status = "未命中" if not hit else "已发送" if sent.get(key) == stamp else "命中"
                line = f"{code} ({frame.dominant_id.iloc[-1]}) {stamp} {text}"
                print(status, line, flush=True)
                if hit and sent.get(key) != stamp:
                    def detail(i):
                        return "  ".join(f"{k.upper()}={v.iloc[i]:.4f}" for k,v in vals.items() if k != "0")
                    period = re.split(r"\s*=\s*", text.strip(), maxsplit=1)[1].split()[0]
                    product = re.sub(r"\d+$", "", code)
                    contract = (f"{code} 主力连续，实际合约 {frame.dominant_id.iloc[-1]}"
                                if code == product + "88" else f"指定合约 {code}")
                    message = (
                        f"品种：{product}（{contract}）\n"
                        f"附言：{note or '（无）'}\n"
                        f"满足时间：{stamp}（K线收盘）\n"
                        f"触发规则：{text}\n"
                        f"本根收盘={frame.close.iloc[-1]:g}  {detail(-1)}"
                    )
                    if len(frame) >= 2:
                        message += f"\n上根（{frame.index[-2]}，{frame.dominant_id.iloc[-2]}）收盘={frame.close.iloc[-2]:g}  {detail(-2)}"
                    if key in pending:
                        message = pending[key][1] + "\n\n" + message
                    pending[key] = stamp, message
        except Exception as exc:
            print(f"{code} 监控失败: {exc}", file=sys.stderr)
            ok = False
    if pending:
        body = "\n\n".join(msg for _, msg in pending.values())
        if not args.send:
            print("邮件预览\n" + body)
        else:
            codes = sorted({k.split()[0] for k in pending})
            title = f"[K线提醒] {','.join(codes)} {len(pending)}条 {now:%m-%d %H:%M}"
            if not send_kline_email(title, body):
                return False
            sent.update({k: stamp for k, (stamp, _) in pending.items()})
            temp = STATE.with_suffix(".tmp")
            temp.write_text(json.dumps(sent, indent=2), encoding="utf8")
            temp.replace(STATE)
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rule", action="append", help="可重复指定，覆盖脚本内 RULES")
    parser.add_argument("--send", action="store_true", help="命中时发送邮件")
    parser.add_argument("--offline", action="store_true", help="只读本地缓存")
    parser.add_argument("--loop", type=int, default=0, help="检查间隔秒数，默认只执行一次")
    args = parser.parse_args()
    if args.loop < 0:
        parser.error("间隔不能为负数")
    try:
        rules = [(s, "", parse_rule(s)) for s in args.rule] if args.rule else configured_rules(RULES)
    except ValueError as exc:
        parser.error(str(exc))
    while True:
        try:
            ok = check(args, rules)
        except Exception as exc:
            print(f"检查失败: {exc}", file=sys.stderr)
            ok = False
        if not args.loop:
            return int(not ok)
        time.sleep(args.loop)


if __name__ == "__main__":
    sys.exit(main())


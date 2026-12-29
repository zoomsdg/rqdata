"""定时跑 strength.py 强弱榜, 把最强两个 / 最弱两个发邮件.

供 Windows 计划任务调用:
    程序:    D:\\tools\\rcdata\\venv\\Scripts\\python.exe   (或你的 python.exe 绝对路径)
    参数:    strength_mail.py
    起始于:  D:\\tools\\rcdata

要跑哪些命令改下面 COMMANDS(一行一条, 直接粘贴 strength.py 的命令行即可),
多条按顺序执行, 每条单独发一封邮件。也可以临时在命令行给一条:
    python strength_mail.py "python strength.py --sector 有色 20260901 --freq 30m --window 3d"

邮件只有主题, 正文为空(明细见 strength_data/ 下的 csv/txt 报告), 主题形如:
    PL,PP;SP,UR. 15:00 12-04 有色 20260901 f 30m w 3d
其中 ';' 前是最强两个(强->弱), 后是最弱两个(仍按强->弱, 最后一个最弱);
时间是截面那根 K 线的结束时间(日线只有日期), 不是发信时间。
COMMANDS 里带 --pillar 的是大K线预警: 由 strength.py 自己判断、有命中才发信(主题如
    [大K线] ru2705, 15:00 12-07, 30m, 3d 化工), 同一根 bar 只发一次(strength_data/bigbar_sent.json),
所以计划任务可以开得比 --recent 更密(如每 30 分钟), 不会重复发。
非交易日(周末/节假日, 按米筐交易日历)直接退出不发邮件, 强制运行加 --force。
截面早于上一个交易日(如米筐登录失败、用了旧缓存)时, 主题前加 [数据过旧]。

不写 end_date 时 strength.py 默认截止到今天, 定时任务里推荐这样写, 每次都是最新截面。
米筐 license 与邮箱账号/授权码都放在项目根目录 .env(不提交, 模板见 .env.example),
计划任务不继承 PowerShell 里临时设的 $env:..., 但 .env 按文件位置读取, 任何工作目录都生效。
运行日志: strength_mail.log(与本文件同目录)。
"""

import datetime as dt
import os
import re
import shlex
import smtplib
import subprocess
import sys
import traceback
import urllib.parse
import urllib.request
from email.header import Header
from email.mime.text import MIMEText

import pandas as pd

from envconf import require  # 读取 .env 里的口令

# ============================ 配置区(按需修改) ============================

COMMANDS = [
    'python strength.py --sector 化工 20260901 --freq 10m --window 3d',
    'python strength.py --sector 有色 20260901 --freq 10m --window 3d',
    'python strength.py --sector 焦煤钢矿 20261007 --freq 10m --window 3d',
    'python strength.py --sector 能源 20261007 --freq 10m --window 3d',
    # 'python strength.py --sector 农产品 20260901 --freq 30m --window 3d --session day',
    # 大K线预警(--pillar)由单独的计划任务 strength_alert 跑(命令写在该任务的参数里),
    # 不放在这里: 两个任务同时刻运行时会各发一封同样的预警。
    # 'python strength.py --pillar 化工 --freq 30m --window 3d --recent 1d',
    # 'python strength.py --pillar 焦煤钢矿 --freq 30m --window 3d --recent 1d',
]

# 跑 strength.py 用的解释器; None = 与运行本脚本的同一个 python
PYTHON = None
TIMEOUT_SEC = 5 * 60          # 单条命令超时
TOP_N = 2                      # 最强/最弱各取几个
MAIL_ON_ERROR = True           # 命令失败时也发一封失败通知

# 邮箱账号/授权码/收件人不写在这里, 放在 .env (见 .env.example):
#   SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_TOKEN / MAIL_TO(多个用逗号分隔)

# ==========================================================================

SMTP_HOST = os.environ.get('SMTP_HOST', 'smtp.qq.com')
SMTP_PORT = int(os.environ.get('SMTP_PORT') or 465)   # 465=SSL; 587=STARTTLS
NOTIFY_BACKEND = os.environ.get('NOTIFY_BACKEND', 'email').strip().lower()
NTFY_SERVER = os.environ.get('NTFY_SERVER', 'https://ntfy.sh').strip().rstrip('/')
NTFY_TOPIC = os.environ.get('NTFY_TOPIC', '').strip()
NTFY_TOKEN = os.environ.get('NTFY_TOKEN', '').strip()
NTFY_PRIORITY = os.environ.get('NTFY_PRIORITY', 'high').strip() or 'high'


def mail_config():
    """在发信时才校验, 缺项时给出提示(不影响 strength.py 本身运行)。"""
    user = require('SMTP_USER', '发件邮箱')
    token = require('SMTP_TOKEN', '邮箱 SMTP 授权码')
    to = [a.strip() for a in require('MAIL_TO', '收件邮箱').split(',') if a.strip()]
    return user, token, to

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
STRENGTH_PY = os.path.join(PROJECT_DIR, 'strength.py')
LOG_FILE = os.path.join(PROJECT_DIR, 'strength_mail.log')
STALE_BEFORE = None   # 截面早于这一天(上一个交易日)视为数据过旧, 由 main 设置


def log(msg):
    line = '[{}] {}'.format(dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), msg)
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        print(line.encode('ascii', 'replace').decode(), flush=True)
    with open(LOG_FILE, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def _send_email(subject, body, config=None):
    try:
        user, token, to = config or mail_config()
        msg = MIMEText(body, 'plain', 'utf-8')
        msg['Subject'] = Header(subject, 'utf-8')
        msg['From'] = user
        msg['To'] = ', '.join(to)
        if SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30)
        else:
            server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30)
            server.starttls()
        server.login(user, token)
        server.sendmail(user, to, msg.as_string())
        server.quit()
        log('邮件已发送: {}'.format(subject))
        return True
    except (Exception, SystemExit) as e:
        log('邮件发送失败: {}'.format(e))
        return False


def _send_ntfy(subject, body):
    """通过 ntfy HTTP API 发送。标题放在 URL 参数，支持中文标题。"""
    if not NTFY_TOPIC:
        raise SystemExit('缺少配置 NTFY_TOPIC（ntfy 订阅主题）')
    query = urllib.parse.urlencode({
        'title': subject or '期货预警',
        'priority': NTFY_PRIORITY,
        'tags': 'warning',
    })
    topic = urllib.parse.quote(NTFY_TOPIC, safe='')
    url = '{}/{}?{}'.format(NTFY_SERVER, topic, query)
    request = urllib.request.Request(
        url,
        data=(body or subject or '').encode('utf-8'),
        headers={'Content-Type': 'text/plain; charset=utf-8'},
        method='POST',
    )
    if NTFY_TOKEN:
        request.add_header('Authorization', 'Bearer ' + NTFY_TOKEN)
    with urllib.request.urlopen(request, timeout=30) as response:
        if not 200 <= response.status < 300:
            raise RuntimeError('HTTP {}'.format(response.status))


def send_email(subject, body):
    """统一通知入口，保留旧函数名以兼容 strength.py 和 kline_mail.py。"""
    try:
        if NOTIFY_BACKEND in ('email', 'smtp', 'mail'):
            return _send_email(subject, body)
        if NOTIFY_BACKEND == 'ntfy':
            _send_ntfy(subject, body)
            log('ntfy 已发送: {}'.format(subject))
            return True
        raise ValueError('NOTIFY_BACKEND 只能是 email 或 ntfy，当前为 {!r}'.format(NOTIFY_BACKEND))
    except (Exception, SystemExit) as e:
        log('{} 发送失败: {}'.format(NOTIFY_BACKEND, e))
        return False


def parse_command(cmd):
    """'python strength.py --sector 有色 ...' -> ['--sector', '有色', ...]"""
    toks = shlex.split(cmd, posix=True)
    while toks and (os.path.basename(toks[0]).lower().startswith('python')
                    or os.path.basename(toks[0]).lower() == 'strength.py'):
        toks.pop(0)
    return toks


def short_desc(argv):
    """['--sector','有色','20260901','--freq','30m','--window','3d'] -> '有色 20260901 f 30m w 3d'"""
    abbr = {'--freq': 'f', '--window': 'w', '--session': 's', '--asof': 'asof'}
    words, opts, i = [], [], 0
    while i < len(argv):
        t = argv[i]
        if t == '--sector' and i + 1 < len(argv):
            words.insert(0, argv[i + 1])
            i += 2
            continue
        if t.startswith('--'):
            has_val = i + 1 < len(argv) and not argv[i + 1].startswith('--')
            if t in abbr and has_val:
                opts += [abbr[t], argv[i + 1]]
            elif has_val:
                opts += [t.lstrip('-'), argv[i + 1]]
            else:
                opts.append(t.lstrip('-'))
            i += 2 if has_val else 1
            continue
        words.append(t)
        i += 1
    return ' '.join(words + opts)


def display_names(codes):
    """RB88 / RB2701 -> RB; 若去掉数字后有重名(同品种不同合约), 保留完整代码。"""
    short = [re.sub(r'\d+$', '', c) for c in codes]
    return short if len(set(short)) == len(short) else list(codes)


def _call_strength(argv):
    """跑 strength.py, 失败抛异常, 成功返回 (stdout, 全部输出)。"""
    env = dict(os.environ, PYTHONIOENCODING='utf-8', MPLBACKEND='Agg')  # Agg: plt.show 不阻塞
    cmd = [PYTHON or sys.executable, STRENGTH_PY] + argv
    proc = subprocess.run(cmd, cwd=PROJECT_DIR, env=env, capture_output=True,
                          timeout=TIMEOUT_SEC, encoding='utf-8', errors='replace')
    out = (proc.stdout or '') + (proc.stderr or '')
    if proc.returncode != 0:
        raise RuntimeError('strength.py 退出码 {}\n{}'.format(proc.returncode, out[-3000:]))
    return proc.stdout or '', out


def run_bigbar(cmd, argv):
    """--pillar 大K线预警: strength.py 自己判断并发信(发信记录也写进本日志), 这里只记结果。"""
    log('开始: {}'.format(cmd))
    stdout, _ = _call_strength(argv)
    lines = [ln for ln in stdout.splitlines()
             if ln.startswith(('[HIT]', '[mail]', '[result]', '[dominant]'))]
    for ln in lines:
        log('  ' + ln)
    # 发信本身由 strength.py 里的 send_email 记进日志; 失败时它只记不抛, 这里从输出识别
    return '邮件发送失败' not in stdout


def run_strength(argv):
    """跑 strength.py, 返回按强弱分排好序的报告 DataFrame。"""
    stdout, out = _call_strength(argv)
    m = re.search(r'^\[data\]\s+已保存\s+(.+\.csv)\s*$', stdout, re.M)
    if not m:
        raise RuntimeError('输出中找不到结果 CSV 路径\n{}'.format(out[-3000:]))
    csv_path = m.group(1).strip()
    rep = pd.read_csv(csv_path, index_col=0, encoding='utf-8-sig')
    return rep.sort_values('强弱分', ascending=False)


def process(cmd):
    argv = parse_command(cmd)
    if '--pillar' in argv or '--pillar2' in argv:
        return run_bigbar(cmd, argv)
    desc = short_desc(argv)
    log('开始: {}'.format(cmd))
    rep = run_strength(argv)
    if len(rep) < 2:
        raise RuntimeError('有效标的不足 2 个, 无法排强弱')
    n = min(TOP_N, len(rep) // 2) or 1
    names = display_names(list(rep.index))
    strong, weak = names[:n], names[-n:]
    asof = pd.to_datetime(rep['asof'], errors='coerce').max() if 'asof' in rep else pd.NaT
    if pd.isna(asof):
        stamp = dt.datetime.now().strftime('%H:%M %m-%d')
    else:       # 米筐分钟 K 线时间戳即 bar 结束时间; 日线时间为 00:00, 只写日期
        stamp = asof.strftime('%m-%d' if asof == asof.normalize() else '%H:%M %m-%d')
    line = '{};{}. {} {}'.format(','.join(strong), ','.join(weak), stamp, desc)
    if pd.notna(asof) and STALE_BEFORE and asof.date() < STALE_BEFORE:
        # 米筐登录失败时 strength.py 会退回旧缓存, 这里提醒结果不是最新
        line = '[数据过旧] ' + line

    log('结果: {}'.format(line))
    return send_email(line, '')         # 只用主题, 正文留空


CALENDAR_CSV = os.path.join(PROJECT_DIR, 'spread_data', 'trading_dates.csv')


def trading_dates(year):
    """当年交易日(含节假日休市信息)。优先米筐在线取并缓存; 取不到用缓存; 都没有返回 None。"""
    try:
        import spread
        import rqdatac
        spread._init_rq()
        days = rqdatac.get_trading_dates('{}0101'.format(year), '{}1231'.format(year), market='cn')
        days = sorted(pd.Timestamp(d).date() for d in days)
        if days:
            os.makedirs(os.path.dirname(CALENDAR_CSV), exist_ok=True)
            old = _read_calendar()
            keep = [d for d in old if d.year != year]
            pd.Series(sorted(keep + days), name='date').to_csv(CALENDAR_CSV, index=False)
            return days
    except BaseException as e:      # 含 SystemExit(缺口令) 与认证失败
        log('[calendar] 在线取交易日历失败, 改用本地缓存: {}'.format(str(e).splitlines()[0][:120]))
    days = [d for d in _read_calendar() if d.year == year]
    return days or None


def _read_calendar():
    if not os.path.exists(CALENDAR_CSV):
        return []
    return [d.date() for d in pd.to_datetime(pd.read_csv(CALENDAR_CSV)['date'])]


def check_trading_day(today):
    """返回 (是否交易日, 上一个交易日或 None)。没有日历时只按周末判断。"""
    days = trading_dates(today.year)
    if days is None:
        log('[calendar] 无交易日历, 只按周末判断(节假日识别不到)')
        prev = today - dt.timedelta(days=1)
        while prev.weekday() >= 5:
            prev -= dt.timedelta(days=1)
        return today.weekday() < 5, prev
    prev = [d for d in days if d < today]
    if not prev:                    # 年初第一天, 上一个交易日在去年
        last = trading_dates(today.year - 1) or []
        prev = last
    return today in days, (prev[-1] if prev else None)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    force = '--force' in argv
    argv = [a for a in argv if a != '--force']
    commands = argv or COMMANDS
    today = dt.date.today()
    is_trading, prev_day = check_trading_day(today)
    if not is_trading and not force:
        log('今天 {} 不是交易日(周末/节假日), 不运行、不发邮件。强制运行加 --force'.format(today))
        return 0
    global STALE_BEFORE
    STALE_BEFORE = prev_day
    ok = True
    for cmd in commands:
        try:
            ok = process(cmd) and ok
        except Exception as e:
            ok = False
            err = ''.join(traceback.format_exception(type(e), e, e.__traceback__))
            log('失败: {}\n{}'.format(cmd, err))
            if MAIL_ON_ERROR:
                stamp = dt.datetime.now().strftime('%Y-%m-%d %H:%M')
                send_email('[失败] 【{}】 {}'.format(stamp, short_desc(parse_command(cmd))),
                           '调用命令: {}\n\n{}'.format(cmd, err))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())

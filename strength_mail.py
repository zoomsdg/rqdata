"""瀹氭椂璺?strength.py 寮哄急姒? 鎶婃渶寮轰袱涓?/ 鏈€寮变袱涓彂閭欢.

渚?Windows 璁″垝浠诲姟璋冪敤:
    绋嬪簭:    D:\\tools\\rcdata\\venv\\Scripts\\python.exe   (鎴栦綘鐨?python.exe 缁濆璺緞)
    鍙傛暟:    strength_mail.py
    璧峰浜?  D:\\tools\\rcdata

瑕佽窇鍝簺鍛戒护鏀逛笅闈?COMMANDS(涓€琛屼竴鏉? 鐩存帴绮樿创 strength.py 鐨勫懡浠よ鍗冲彲),
澶氭潯鎸夐『搴忔墽琛? 姣忔潯鍗曠嫭鍙戜竴灏侀偖浠躲€備篃鍙互涓存椂鍦ㄥ懡浠よ缁欎竴鏉?
    python strength_mail.py "python strength.py --sector 鏈夎壊 20260901 --freq 30m --window 3d"

閭欢鍙湁涓婚, 姝ｆ枃涓虹┖(鏄庣粏瑙?strength_data/ 涓嬬殑 csv/txt 鎶ュ憡), 涓婚褰㈠:
    PL,PP;SP,UR. 15:00 12-04 鏈夎壊 20260901 f 30m w 3d
鍏朵腑 ';' 鍓嶆槸鏈€寮轰袱涓?寮?>寮?, 鍚庢槸鏈€寮变袱涓?浠嶆寜寮?>寮? 鏈€鍚庝竴涓渶寮?;
鏃堕棿鏄埅闈㈤偅鏍?K 绾跨殑缁撴潫鏃堕棿(鏃ョ嚎鍙湁鏃ユ湡), 涓嶆槸鍙戜俊鏃堕棿銆?COMMANDS 閲屽甫 --pillar 鐨勬槸澶绾块璀? 鐢?strength.py 鑷繁鍒ゆ柇銆佹湁鍛戒腑鎵嶅彂淇?涓婚濡?    [澶绾縘 ru2705, 15:00 12-07, 30m, 3d 鍖栧伐), 鍚屼竴鏍?bar 鍙彂涓€娆?strength_data/bigbar_sent.json),
鎵€浠ヨ鍒掍换鍔″彲浠ュ紑寰楁瘮 --recent 鏇村瘑(濡傛瘡 30 鍒嗛挓), 涓嶄細閲嶅鍙戙€?闈炰氦鏄撴棩(鍛ㄦ湯/鑺傚亣鏃? 鎸夌背绛愪氦鏄撴棩鍘?鐩存帴閫€鍑轰笉鍙戦偖浠? 寮哄埗杩愯鍔?--force銆?鎴潰鏃╀簬涓婁竴涓氦鏄撴棩(濡傜背绛愮櫥褰曞け璐ャ€佺敤浜嗘棫缂撳瓨)鏃? 涓婚鍓嶅姞 [鏁版嵁杩囨棫]銆?
涓嶅啓 end_date 鏃?strength.py 榛樿鎴鍒颁粖澶? 瀹氭椂浠诲姟閲屾帹鑽愯繖鏍峰啓, 姣忔閮芥槸鏈€鏂版埅闈€?绫崇瓙 license 涓庨偖绠辫处鍙?鎺堟潈鐮侀兘鏀惧湪椤圭洰鏍圭洰褰?.env(涓嶆彁浜? 妯℃澘瑙?.env.example),
璁″垝浠诲姟涓嶇户鎵?PowerShell 閲屼复鏃惰鐨?$env:..., 浣?.env 鎸夋枃浠朵綅缃鍙? 浠讳綍宸ヤ綔鐩綍閮界敓鏁堛€?杩愯鏃ュ織: strength_mail.log(涓庢湰鏂囦欢鍚岀洰褰?銆?"""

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

from envconf import require  # 璇诲彇 .env 閲岀殑鍙ｄ护

# ============================ 閰嶇疆鍖?鎸夐渶淇敼) ============================

COMMANDS = [
    'python strength.py --sector 鍖栧伐 20260901 --freq 5m --window 2d',
    'python strength.py --sector 鏈夎壊 20260901 --freq 5m --window 2d',
    'python strength.py --sector 鐒︾叅閽㈢熆 20261007 --freq 5m --window 2d',
    'python strength.py --sector 鑳芥簮 20261007 --freq 5m --window 2d',
    # 'python strength.py --sector 鍐滀骇鍝?20260901 --freq 30m --window 3d --session day',
    # 澶绾块璀?--pillar)鐢卞崟鐙殑璁″垝浠诲姟 strength_alert 璺?鍛戒护鍐欏湪璇ヤ换鍔＄殑鍙傛暟閲?,
    # 涓嶆斁鍦ㄨ繖閲? 涓や釜浠诲姟鍚屾椂鍒昏繍琛屾椂浼氬悇鍙戜竴灏佸悓鏍风殑棰勮銆?    # 'python strength.py --pillar 鍖栧伐 --freq 30m --window 3d --recent 1d',
    # 'python strength.py --pillar 鐒︾叅閽㈢熆 --freq 30m --window 3d --recent 1d',
]

# 璺?strength.py 鐢ㄧ殑瑙ｉ噴鍣? None = 涓庤繍琛屾湰鑴氭湰鐨勫悓涓€涓?python
PYTHON = None
TIMEOUT_SEC = 5 * 60          # 鍗曟潯鍛戒护瓒呮椂
TOP_N = 2                      # 鏈€寮?鏈€寮卞悇鍙栧嚑涓?MAIL_ON_ERROR = True           # 鍛戒护澶辫触鏃朵篃鍙戜竴灏佸け璐ラ€氱煡

# 閭璐﹀彿/鎺堟潈鐮?鏀朵欢浜轰笉鍐欏湪杩欓噷, 鏀惧湪 .env (瑙?.env.example):
#   SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_TOKEN / MAIL_TO(澶氫釜鐢ㄩ€楀彿鍒嗛殧)

# ==========================================================================

SMTP_HOST = os.environ.get('SMTP_HOST', 'smtp.qq.com')
SMTP_PORT = int(os.environ.get('SMTP_PORT') or 465)   # 465=SSL; 587=STARTTLS
NOTIFY_BACKEND = os.environ.get('NOTIFY_BACKEND', 'email').strip().lower()
NTFY_SERVER = os.environ.get('NTFY_SERVER', 'https://ntfy.sh').strip().rstrip('/')
NTFY_TOPIC = os.environ.get('NTFY_TOPIC', '').strip()
NTFY_TOKEN = os.environ.get('NTFY_TOKEN', '').strip()
NTFY_PRIORITY = os.environ.get('NTFY_PRIORITY', 'high').strip() or 'high'


def mail_config():
    """鍦ㄥ彂淇℃椂鎵嶆牎楠? 缂洪」鏃剁粰鍑烘彁绀?涓嶅奖鍝?strength.py 鏈韩杩愯)銆?""
    user = require('SMTP_USER', '鍙戜欢閭')
    token = require('SMTP_TOKEN', '閭 SMTP 鎺堟潈鐮?)
    to = [a.strip() for a in require('MAIL_TO', '鏀朵欢閭').split(',') if a.strip()]
    return user, token, to

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
STRENGTH_PY = os.path.join(PROJECT_DIR, 'strength.py')
LOG_FILE = os.path.join(PROJECT_DIR, 'strength_mail.log')
STALE_BEFORE = None   # 鎴潰鏃╀簬杩欎竴澶?涓婁竴涓氦鏄撴棩)瑙嗕负鏁版嵁杩囨棫, 鐢?main 璁剧疆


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
        log('閭欢宸插彂閫? {}'.format(subject))
        return True
    except (Exception, SystemExit) as e:
        log('閭欢鍙戦€佸け璐? {}'.format(e))
        return False


def _send_ntfy(subject, body):
    """閫氳繃 ntfy HTTP API 鍙戦€併€傛爣棰樻斁鍦?URL 鍙傛暟锛屾敮鎸佷腑鏂囨爣棰樸€?""
    if not NTFY_TOPIC:
        raise SystemExit('缂哄皯閰嶇疆 NTFY_TOPIC锛坣tfy 璁㈤槄涓婚锛?)
    query = urllib.parse.urlencode({
        'title': subject or '鏈熻揣棰勮',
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
    """缁熶竴閫氱煡鍏ュ彛锛屼繚鐣欐棫鍑芥暟鍚嶄互鍏煎 strength.py 鍜?kline_mail.py銆?""
    try:
        if NOTIFY_BACKEND in ('email', 'smtp', 'mail'):
            return _send_email(subject, body)
        if NOTIFY_BACKEND == 'ntfy':
            _send_ntfy(subject, body)
            log('ntfy 宸插彂閫? {}'.format(subject))
            return True
        raise ValueError('NOTIFY_BACKEND 鍙兘鏄?email 鎴?ntfy锛屽綋鍓嶄负 {!r}'.format(NOTIFY_BACKEND))
    except (Exception, SystemExit) as e:
        log('{} 鍙戦€佸け璐? {}'.format(NOTIFY_BACKEND, e))
        return False


def parse_command(cmd):
    """'python strength.py --sector 鏈夎壊 ...' -> ['--sector', '鏈夎壊', ...]"""
    toks = shlex.split(cmd, posix=True)
    while toks and (os.path.basename(toks[0]).lower().startswith('python')
                    or os.path.basename(toks[0]).lower() == 'strength.py'):
        toks.pop(0)
    return toks


def short_desc(argv):
    """['--sector','鏈夎壊','20260901','--freq','30m','--window','3d'] -> '鏈夎壊 20260901 f 30m w 3d'"""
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
    """RB88 / RB2701 -> RB; 鑻ュ幓鎺夋暟瀛楀悗鏈夐噸鍚?鍚屽搧绉嶄笉鍚屽悎绾?, 淇濈暀瀹屾暣浠ｇ爜銆?""
    short = [re.sub(r'\d+$', '', c) for c in codes]
    return short if len(set(short)) == len(short) else list(codes)


def _call_strength(argv):
    """璺?strength.py, 澶辫触鎶涘紓甯? 鎴愬姛杩斿洖 (stdout, 鍏ㄩ儴杈撳嚭)銆?""
    env = dict(os.environ, PYTHONIOENCODING='utf-8', MPLBACKEND='Agg')  # Agg: plt.show 涓嶉樆濉?    cmd = [PYTHON or sys.executable, STRENGTH_PY] + argv
    proc = subprocess.run(cmd, cwd=PROJECT_DIR, env=env, capture_output=True,
                          timeout=TIMEOUT_SEC, encoding='utf-8', errors='replace')
    out = (proc.stdout or '') + (proc.stderr or '')
    if proc.returncode != 0:
        raise RuntimeError('strength.py 閫€鍑虹爜 {}\n{}'.format(proc.returncode, out[-3000:]))
    return proc.stdout or '', out


def run_bigbar(cmd, argv):
    """--pillar 澶绾块璀? strength.py 鑷繁鍒ゆ柇骞跺彂淇?鍙戜俊璁板綍涔熷啓杩涙湰鏃ュ織), 杩欓噷鍙缁撴灉銆?""
    log('寮€濮? {}'.format(cmd))
    stdout, _ = _call_strength(argv)
    lines = [ln for ln in stdout.splitlines()
             if ln.startswith(('[HIT]', '[mail]', '[result]', '[dominant]'))]
    for ln in lines:
        log('  ' + ln)
    # 鍙戜俊鏈韩鐢?strength.py 閲岀殑 send_email 璁拌繘鏃ュ織; 澶辫触鏃跺畠鍙涓嶆姏, 杩欓噷浠庤緭鍑鸿瘑鍒?    return '閭欢鍙戦€佸け璐? not in stdout


def run_strength(argv):
    """璺?strength.py, 杩斿洖鎸夊己寮卞垎鎺掑ソ搴忕殑鎶ュ憡 DataFrame銆?""
    stdout, out = _call_strength(argv)
    m = re.search(r'^\[data\]\s+宸蹭繚瀛榎s+(.+\.csv)\s*$', stdout, re.M)
    if not m:
        raise RuntimeError('杈撳嚭涓壘涓嶅埌缁撴灉 CSV 璺緞\n{}'.format(out[-3000:]))
    csv_path = m.group(1).strip()
    rep = pd.read_csv(csv_path, index_col=0, encoding='utf-8-sig')
    return rep.sort_values('寮哄急鍒?, ascending=False)


def process(cmd):
    argv = parse_command(cmd)
    if '--pillar' in argv or '--pillar2' in argv:
        return run_bigbar(cmd, argv)
    desc = short_desc(argv)
    log('寮€濮? {}'.format(cmd))
    rep = run_strength(argv)
    if len(rep) < 2:
        raise RuntimeError('鏈夋晥鏍囩殑涓嶈冻 2 涓? 鏃犳硶鎺掑己寮?)
    n = min(TOP_N, len(rep) // 2) or 1
    names = display_names(list(rep.index))
    strong, weak = names[:n], names[-n:]
    asof = pd.to_datetime(rep['asof'], errors='coerce').max() if 'asof' in rep else pd.NaT
    if pd.isna(asof):
        stamp = dt.datetime.now().strftime('%H:%M %m-%d')
    else:       # 绫崇瓙鍒嗛挓 K 绾挎椂闂存埑鍗?bar 缁撴潫鏃堕棿; 鏃ョ嚎鏃堕棿涓?00:00, 鍙啓鏃ユ湡
        stamp = asof.strftime('%m-%d' if asof == asof.normalize() else '%H:%M %m-%d')
    line = '{};{}. {} {}'.format(','.join(strong), ','.join(weak), stamp, desc)
    if pd.notna(asof) and STALE_BEFORE and asof.date() < STALE_BEFORE:
        # 绫崇瓙鐧诲綍澶辫触鏃?strength.py 浼氶€€鍥炴棫缂撳瓨, 杩欓噷鎻愰啋缁撴灉涓嶆槸鏈€鏂?        line = '[鏁版嵁杩囨棫] ' + line

    log('缁撴灉: {}'.format(line))
    return send_email(line, '')         # 鍙敤涓婚, 姝ｆ枃鐣欑┖


CALENDAR_CSV = os.path.join(PROJECT_DIR, 'spread_data', 'trading_dates.csv')


def trading_dates(year):
    """褰撳勾浜ゆ槗鏃?鍚妭鍋囨棩浼戝競淇℃伅)銆備紭鍏堢背绛愬湪绾垮彇骞剁紦瀛? 鍙栦笉鍒扮敤缂撳瓨; 閮芥病鏈夎繑鍥?None銆?""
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
    except BaseException as e:      # 鍚?SystemExit(缂哄彛浠? 涓庤璇佸け璐?        log('[calendar] 鍦ㄧ嚎鍙栦氦鏄撴棩鍘嗗け璐? 鏀圭敤鏈湴缂撳瓨: {}'.format(str(e).splitlines()[0][:120]))
    days = [d for d in _read_calendar() if d.year == year]
    return days or None


def _read_calendar():
    if not os.path.exists(CALENDAR_CSV):
        return []
    return [d.date() for d in pd.to_datetime(pd.read_csv(CALENDAR_CSV)['date'])]


def check_trading_day(today):
    """杩斿洖 (鏄惁浜ゆ槗鏃? 涓婁竴涓氦鏄撴棩鎴?None)銆傛病鏈夋棩鍘嗘椂鍙寜鍛ㄦ湯鍒ゆ柇銆?""
    days = trading_dates(today.year)
    if days is None:
        log('[calendar] 鏃犱氦鏄撴棩鍘? 鍙寜鍛ㄦ湯鍒ゆ柇(鑺傚亣鏃ヨ瘑鍒笉鍒?')
        prev = today - dt.timedelta(days=1)
        while prev.weekday() >= 5:
            prev -= dt.timedelta(days=1)
        return today.weekday() < 5, prev
    prev = [d for d in days if d < today]
    if not prev:                    # 骞村垵绗竴澶? 涓婁竴涓氦鏄撴棩鍦ㄥ幓骞?        last = trading_dates(today.year - 1) or []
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
        log('浠婂ぉ {} 涓嶆槸浜ゆ槗鏃?鍛ㄦ湯/鑺傚亣鏃?, 涓嶈繍琛屻€佷笉鍙戦偖浠躲€傚己鍒惰繍琛屽姞 --force'.format(today))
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
            log('澶辫触: {}\n{}'.format(cmd, err))
            if MAIL_ON_ERROR:
                stamp = dt.datetime.now().strftime('%Y-%m-%d %H:%M')
                send_email('[澶辫触] 銆恵}銆?{}'.format(stamp, short_desc(parse_command(cmd))),
                           '璋冪敤鍛戒护: {}\n\n{}'.format(cmd, err))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())




"""定时跑 strength.py 强弱榜, 把最强两个 / 最弱两个发邮件.

供 Windows 计划任务调用:
    程序:    D:\\tools\\rcdata\\venv\\Scripts\\python.exe   (或你的 python.exe 绝对路径)
    参数:    strength_mail.py
    起始于:  D:\\tools\\rcdata

要跑哪些命令改下面 COMMANDS(一行一条, 直接粘贴 strength.py 的命令行即可),
多条按顺序执行, 每条单独发一封邮件。也可以临时在命令行给一条:
    python strength_mail.py "python strength.py --sector 有色 20260901 --freq 30m --window 3d"

邮件主题/正文首行形如:
    PL,PP;SP,UR 【2026-12-04 14:30】 有色 20260901 f 30m w 3d
其中 ';' 前是最强两个(强->弱), 后是最弱两个(仍按强->弱, 最后一个最弱)。
正文附 strength.py 的 txt 文字报告。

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
from email.header import Header
from email.mime.text import MIMEText

import pandas as pd

from envconf import require  # 读取 .env 里的口令

# ============================ 配置区(按需修改) ============================

COMMANDS = [
    'python strength.py --sector 有色 20260901 --freq 30m --window 3d',
    # 'python strength.py --sector 农产品 20260901 --freq 30m --window 3d --session day',
]

# 跑 strength.py 用的解释器; None = 与运行本脚本的同一个 python
PYTHON = None
TIMEOUT_SEC = 30 * 60          # 单条命令超时
TOP_N = 2                      # 最强/最弱各取几个
MAIL_ON_ERROR = True           # 命令失败时也发一封失败通知

# 邮箱账号/授权码/收件人不写在这里, 放在 .env (见 .env.example):
#   SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_TOKEN / MAIL_TO(多个用逗号分隔)

# ==========================================================================

SMTP_HOST = os.environ.get('SMTP_HOST', 'smtp.qq.com')
SMTP_PORT = int(os.environ.get('SMTP_PORT') or 465)   # 465=SSL; 587=STARTTLS


def mail_config():
    """在发信时才校验, 缺项时给出提示(不影响 strength.py 本身运行)。"""
    user = require('SMTP_USER', '发件邮箱')
    token = require('SMTP_TOKEN', '邮箱 SMTP 授权码')
    to = [a.strip() for a in require('MAIL_TO', '收件邮箱').split(',') if a.strip()]
    return user, token, to

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
STRENGTH_PY = os.path.join(PROJECT_DIR, 'strength.py')
LOG_FILE = os.path.join(PROJECT_DIR, 'strength_mail.log')


def log(msg):
    line = '[{}] {}'.format(dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), msg)
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        print(line.encode('ascii', 'replace').decode(), flush=True)
    with open(LOG_FILE, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def send_email(subject, body):
    try:
        user, token, to = mail_config()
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


def run_strength(argv):
    """跑 strength.py, 返回 (报告 DataFrame, txt 报告文本, 完整输出)。"""
    env = dict(os.environ, PYTHONIOENCODING='utf-8', MPLBACKEND='Agg')  # Agg: plt.show 不阻塞
    cmd = [PYTHON or sys.executable, STRENGTH_PY] + argv
    proc = subprocess.run(cmd, cwd=PROJECT_DIR, env=env, capture_output=True,
                          timeout=TIMEOUT_SEC, encoding='utf-8', errors='replace')
    out = (proc.stdout or '') + (proc.stderr or '')
    if proc.returncode != 0:
        raise RuntimeError('strength.py 退出码 {}\n{}'.format(proc.returncode, out[-3000:]))
    m = re.search(r'^\[data\]\s+已保存\s+(.+\.csv)\s*$', proc.stdout, re.M)
    if not m:
        raise RuntimeError('输出中找不到结果 CSV 路径\n{}'.format(out[-3000:]))
    csv_path = m.group(1).strip()
    rep = pd.read_csv(csv_path, index_col=0, encoding='utf-8-sig')
    rep = rep.sort_values('强弱分', ascending=False)
    txt_path = os.path.splitext(csv_path)[0] + '.txt'
    txt = ''
    if os.path.exists(txt_path):
        with open(txt_path, encoding='utf-8-sig') as f:
            txt = f.read()
    return rep, txt, out


def process(cmd):
    argv = parse_command(cmd)
    desc = short_desc(argv)
    log('开始: {}'.format(cmd))
    rep, txt, _ = run_strength(argv)
    if len(rep) < 2:
        raise RuntimeError('有效标的不足 2 个, 无法排强弱')
    n = min(TOP_N, len(rep) // 2) or 1
    names = display_names(list(rep.index))
    strong, weak = names[:n], names[-n:]
    stamp = dt.datetime.now().strftime('%Y-%m-%d %H:%M')
    line = '{};{} 【{}】 {}'.format(','.join(strong), ','.join(weak), stamp, desc)

    detail = ['{:<8} {:>7.1f}'.format(nm, s) for nm, s in zip(names, rep['强弱分'])]
    body = '\n'.join([line, '',
                      '截面时间: {}'.format(rep['asof'].max() if 'asof' in rep else 'NA'),
                      '调用命令: {}'.format(cmd), '',
                      '强弱分(强->弱):'] + detail + ['', '-' * 60, txt])
    log('结果: {}'.format(line))
    return send_email(line, body)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    commands = argv or COMMANDS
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

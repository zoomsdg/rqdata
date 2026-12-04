"""读取项目根目录的 .env, 把其中的口令/账号放进环境变量.

口令一律不写进代码: 本地放在 .env(已在 .gitignore, 不会提交),
仓库里只提交 .env.example 作模板。已存在的同名环境变量优先, 不会被 .env 覆盖,
所以临时换口令仍可用 $env:password = "..." 。

.env 格式(每行 KEY=VALUE, # 开头为注释, 值可加引号):
    password=米筐 license
    SMTP_TOKEN=邮箱授权码
"""

import os

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(PROJECT_DIR, '.env')


def load_env(path=ENV_FILE):
    """把 .env 读进 os.environ(不覆盖已有变量)。文件不存在时什么也不做。"""
    if not os.path.exists(path):
        return
    with open(path, encoding='utf-8-sig') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, val = line.split('=', 1)
            key, val = key.strip(), val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in '"\'':
                val = val[1:-1]
            if key and key not in os.environ:
                os.environ[key] = val


def require(name, hint=''):
    """取必需的配置项, 缺失时给出明确提示后退出。"""
    load_env()
    val = os.environ.get(name, '').strip()
    if not val:
        raise SystemExit(
            '缺少配置 {}{}。\n请在 {} 中加一行  {}=...  (模板见 .env.example), '
            '或先设环境变量: $env:{} = "..."'.format(
                name, '(' + hint + ')' if hint else '', ENV_FILE, name, name))
    return val


load_env()

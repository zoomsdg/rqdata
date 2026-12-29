"""期货多空强弱评分工具(板块/模块内标的横截面比较).

只依赖每根 K 线的六个字段 open/high/low/close/volume/open_interest
(有 total_turnover 时额外用于 VWAP 与流动性), 算出多维强弱指标,
再在同一时刻做**横截面**标准化与排名, 输出板块内的多空强弱榜。

用法:
    python strength.py <品种或合约> [...] <start_date> [end_date] [--freq 30m] [--window 3d]
    python strength.py --sector <板块名> <start_date> [end_date] [...]
    python strength.py --list-sectors
    python strength.py --pillar <板块名或品种> [...] --freq 30m --window 3d --recent 3h [--download 5m]

大K线预警(--pillar):
    python strength.py --pillar 化工 --freq 30m --window 3d --recent 3h
    python strength.py --pillar ru cu al zn ni --freq 30m --window 3d --recent 3h
    默认从米筐下载 5m 主力 K 线(沿用 spread_data/ 缓存, 已有只补尾部), 本地按时钟合并成 30m;
    最近 3h(交易时长, 30m 即最近 6 根)里若有某根 30m 的涨跌 |收-前收| 大于它之前 3 个交易日
    全部 K 线的涨跌, 就发邮件, 主题形如  [大K线] rb2703, 11:00 12-07, 30m, 3d 化工
    (合约为该 bar 所属实际主力, 时间为命中的最早那根 bar 的结束时间)。每个品种只报最早的一根;
    同一根 bar 只发一次(记录在 strength_data/bigbar_sent.json, --resend 忽略记录)。
    --vs opposite 改为只需大于前 3 天里最大的**反向**涨跌; --no-mail 只打印不发信。

示例:
    $env:password = "新口令"

    python strength.py --list-sectors                              # 1. 看有哪些板块

    python strength.py --sector 有色 20261101 20270131 --freq 30m --window 3d
    python strength.py --sector 农产品 20261101 20270131  --freq 30m --window 3d --session day
    python strength.py ru cu al zn ni 20261101 20270131  --freq 30m
    python strength.py --sector 焦煤钢矿 20261101 20270131  --freq 1d --window 20
    python strength.py --sector 化工 20261101 20270131 --freq 5m --window 1d
    

夜盘结构不一致(板块内常见: 农产品只有 CS 有夜盘, 有色的 LC/PS/SI 无夜盘, 贵金属 AG/AU
到 02:30 而 PD/PT 无夜盘)时, 固定 bar 数的窗口覆盖的物理时长不同, 横截面就不可比:
实测 BU 有夜盘 345 bar/日、EC 无夜盘 225 bar/日, 同样的 --window 60 覆盖时长差 53%,
足以让排名完全反转(EC2612 从第 1 变成倒数第 1)。两个办法:
    --window 3d     按各品种自己的 bar/日折算, 保留夜盘, 覆盖同样多的交易日(推荐)
    --session day   只用公共日盘时段, 所有品种落在同一个时钟上, 代价是丢掉夜盘信息

换月处理, 按优先级:
  1. 换成实际主力合约(首选) —— XX88 行情自带 dominant_id 列, 标明每根 bar 属于哪个实际
     合约, bar 级精确。若窗口内 dominant_id 不唯一(跨了换月), 就把标的从 RB88 换成截面
     时刻的实际主力合约 RB2701: 它换月前也一直在交易, 有自己完全连续的 OHLCV+OI。
     这比回补彻底 —— 回补只能接上价格, 而 XX88 的成交量与持仓量分属两个不同合约, 接不上。
     代价: 该合约成为主力前成交量基数低, vol_z/oir 会偏高(机械效应, 非资金涌入)。
  2. 比例回补(退路) —— 仍用 XX88 时, 价格按比例回补使序列连续, 而不是把跳空那根置 NaN
     (后者只会把跳空推迟一根); 持仓量在换月点是"旧主力 -> 新主力"的台阶而非真实增减仓,
     会被置 NaN 排除(置 0 会被四象限读成"减仓", 同样是假信号)。
  3. 换月点识别同样优先用 dominant_id。启发式(价格跳变 AND 持仓量台阶)只在没有该列时兜底,
     且并不可靠: 实测 RB 在 2026-08-31 21:30 的真实换月, 价格只跳 1.36%(未超 8*sigma)、
     |dOI|/OI 只有 0.33(未超阈值), 启发式一处都没检出。
  具体合约(BU2609)没有换月概念, 不做任何回补 —— 它的跳空是真实隔夜跳空, 持仓量剧变是
  真实增减仓, 都是有信息的。--dominant-map 可在解析阶段额外调 get_dominant(数据缺
  dominant_id 时有用, 如 XX99 指数合约); --no-adjust 关闭全部换月处理。

标的写法:
    ru / RU        纯字母 -> 主力连续合约 RU88 (后缀可用 --dominant 改, 88 主力 / 99 指数)
    ru2701         带数字 -> 具体合约, 原样使用

输出:
    strength_data/strength_<tag>_<freq>_<start>_<end>.csv   横截面明细
    charts/strength_<tag>_<freq>_<start>_<end>.png          强弱榜 + 维度热力图
    strength_data/strength_<tag>_<freq>_<start>_<end>.txt   文字报告(首行为调用命令)

--------------------------------------------------------------------------
参数各管什么(以 --sector 有色 20260901 20260915 --freq 30m --window 3d 为例)
--------------------------------------------------------------------------
20260901  start  历史区间起点。决定两件事:
                 (a) 取数从 start 再往前多留一段(_pad_days)给指标预热, 不影响截面;
                 (b) "绝对分位"(图中灰点)= 截面值在 [start, 截面时刻] 这段自身历史里的分位。
                 所以改 start 主要移动灰点; 强弱分/排名(柱子)基本不变(只差在指标预热长度)。
                 区间太短(如几天)时分位样本少, 灰点容易贴边, 建议 >= 1 个月。
20260915  end    数据截止日, 也决定截面时刻: 取各标的在 end 之前**共同**有数据的最后一根 bar
                 (有夜盘的会被截到无夜盘品种的收盘, 见 [align])。end 写未来日期 = 用到最新。
                 强弱榜只反映这一个时刻; 想看某天的榜用 --asof。
--freq 30m       K 线周期。所有指标都在这个粒度上算: 周期越小越敏感、噪声越大,
                 每日 bar 数、VR 判读阈值、vol_z 的日内季节基准都随之变化。
--window 3d      回看窗口 = 3 个交易日, 按各品种自己的 bar/日折算成根数
                 (30m 有夜盘约 16 根/日 -> 48 根, 无夜盘约 8 根/日 -> 24 根)。
                 它定义"强"的时间尺度: 柱子回答的是"过去 3 个交易日谁最强"。
                 写纯数字(如 60)则是固定 60 根, 夜盘结构不同的品种会覆盖不同时长。

--------------------------------------------------------------------------
怎么读图 charts/strength_*.png
--------------------------------------------------------------------------
左图 柱子  强弱分(-100~+100), 板块内**横截面相对**强弱: 各指标在板块内排名映射到 [-1,1],
           按 COMPOSITE_WEIGHTS 加权。红 = 强于板块中位, 绿 = 弱于中位; 柱端数字即强弱分。
           它是排名合成的, 板块整体齐涨时也必然有一半是绿的 —— 绿只表示"相对落后"。
左图 灰点  绝对分位(0~100), 映射成 (分位-50)*2 画在同一横轴上: 灰点在 0 右侧 = 当前强于
           自身历史中位, 在 +80 附近 = 处于自身历史前 10%。用来区分"相对强"与"绝对强":
             柱红 + 点右  真强(板块内领先且自身也在高位)      -> 多头首选
             柱绿 + 点右  板块普涨中的落后者(本身仍在涨)       -> 不宜当空头腿
             柱红 + 点左  弱势板块里的抗跌者(本身并不强)
             柱绿 + 点左  真弱                                  -> 空头首选
右图 热力图 五个维度各自的板块内得分(-1~1, 该维度下各指标排名的平均), 红强绿弱:
           幅度(涨跌多少) / 趋势质量(走得顺不顺) / 微观结构(K 线收在高位还是低位) /
           订单流(主动买卖与 VWAP 位置) / 持仓量(增仓方向)。
           用来看强弱分**由什么驱动**: 幅度、趋势、订单流、持仓同向 = 共振, 更可信;
           例如幅度弱但持仓量维度很红(价没动、资金先进场), 是潜在转强的线索。
           热力图是等权平均, 强弱分是加权合成, 两者不会一一对应。

--------------------------------------------------------------------------
指标体系(全部无量纲, 或已除以自身波动, 因此可跨品种比较)
--------------------------------------------------------------------------
A 幅度      z_disp        (C_t-C_t-n)/(sigma_1bar*sqrt(n))  相对随机游走的标准差倍数
            atr_disp      (C_t-C_t-n)/ATR(n)                以 ATR 为单位的位移
B 趋势质量  er            Kaufman 效率比 |净位移|/sum|逐根位移|, [0,1]
            reg_t / r2    log 收盘对时间回归的斜率 t 值与 R^2
            di_diff       (+DI - -DI)/(+DI + -DI), [-1,1];  adx 为强度
            vr            方差比 Var(r_q)/(q*Var(r_1)) >1 动量 / <1 均值回复(状态开关)
            trendiness    sigma_c2c / sigma_Parkinson, 高=单边 低=日内拉锯
C 微观结构  clv           收盘位置 ((C-L)-(H-C))/(H-L) 的 EMA, [-1,1]
            body_eff      实体效率 |C-O|/(H-L)
            shadow_asym   (下影-上影)/(H-L), >0 下方承接强
            mfe_mae_edge  sign(C-O)*(MFE-MAE)/(MFE+MAE), 单根内推进质量, [-1,1]
D 订单流    bvc           BVC 主动买卖失衡 2*Phi(r/sigma)-1 的成交量加权, [-1,1]
            cmf           Chaikin Money Flow  sum(CLV*V)/sum(V), [-1,1]
            vwap_dev      (C-VWAP)/ATR ;  above_vwap 收在 VWAP 上方的 bar 占比
E 持仓量    oir           |dOI|/V 开平强度, ->1 新资金建仓 ->0 老仓换手
            oi_signed     sum(sign(dC)*dOI)/sum(V) 带方向的净开仓强度, [-1,1]
            quadrant      价涨仓增/价跌仓增 四象限得分(涨跌按 C-前C), [-1,1]
            oi_turn       OI/V 持仓周转(平均持仓时长代理)
            push_eff      每 1% 净增仓推动的 ATR 数(诊断用, 不进合成分)
F 流动性    vol_z         成交量相对同一 minute-of-day 历史中位数的 log 比(已去日内季节性)
            amihud        |r|/成交额 冲击成本
G 波动      atr_pct       ATR/C ;  semivar_ratio 下行/上行半方差比 >1 跌得更急
--------------------------------------------------------------------------
合成: 每项先在板块内做横截面排名(或 z), 映射到 [-1,1] 后加权求和, 输出 -100~+100。
      同时给出每项在**自身历史**中的时序分位, 用于区分"板块内最强"与"绝对也强"。
"""

import argparse
import datetime as dt
import os
import re
import sys

import matplotlib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from spread import (
    DATA_DIR,
    PROJECT_DIR,
    _ensure_data,
    _init_rq,
    _slice,
    normalize_freq,
)

matplotlib.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
matplotlib.rcParams['axes.unicode_minus'] = False

OUT_DIR = os.path.join(PROJECT_DIR, 'strength_data')
INFO_CSV = os.path.join(PROJECT_DIR, 'all_infor.csv')

UP_COLOR = '#d62728'    # 强: 红
DOWN_COLOR = '#2ca02c'  # 弱: 绿

# 合成权重: 键为指标列名, 值为权重(和为 1)
COMPOSITE_WEIGHTS = {
    'z_disp':       0.20,   # A 幅度
    'er_signed':    0.15,   # B 趋势质量
    'reg_t':        0.10,
    'di_diff':      0.05,
    'clv':          0.08,   # C 微观结构
    'mfe_mae_edge': 0.07,
    'bvc':          0.12,   # D 订单流
    'cmf':          0.08,
    'oi_signed':    0.10,   # E 持仓量
    'above_vwap_c': 0.05,   # 位置锚
}

# 进入横截面表的全部列(顺序即展示顺序)
FEATURE_COLS = [
    'ret', 'z_disp', 'atr_disp',                                             # A
    'er', 'er_signed', 'reg_t', 'r2', 'di_diff', 'adx', 'vr', 'trendiness',  # B
    'clv', 'body_eff', 'shadow_asym', 'mfe_mae_edge',                        # C
    'bvc', 'cmf', 'vwap_dev', 'above_vwap', 'above_vwap_c',                  # D
    'oir', 'oi_signed', 'quadrant', 'oi_turn', 'push_eff',                   # E
    'vol_z', 'amihud',                                                       # F
    'atr_pct', 'semivar_ratio',                                              # G
]

# 维度归属, 用于热力图分组展示
DIMENSIONS = [
    ('幅度',     ['z_disp', 'atr_disp']),
    ('趋势质量', ['er_signed', 'reg_t', 'di_diff']),
    ('微观结构', ['clv', 'mfe_mae_edge', 'shadow_asym']),
    ('订单流',   ['bvc', 'cmf', 'above_vwap_c']),
    ('持仓量',   ['oi_signed', 'quadrant', 'oir']),
]

_CODE_TAIL_RE = re.compile(r'\d')


# ---------------------------------------------------------------- 小工具 ----

def _norm_cdf(x):
    """标准正态 CDF 的 tanh 近似(误差 < 1e-4), 纯 numpy, 避免引入 scipy."""
    x = np.asarray(x, dtype=float)
    return 0.5 * (1.0 + np.tanh(0.7988 * x * (1.0 + 0.04417 * x * x)))


def _wilder(s, n):
    """Wilder 平滑(ATR/DMI 用的那种 EMA)."""
    return s.ewm(alpha=1.0 / n, adjust=False).mean()


def _safe_div(a, b):
    """逐元素除, 分母为 0 时给 NaN."""
    if isinstance(b, pd.Series):
        b = b.replace(0, np.nan)
    else:
        b = pd.Series(np.where(b == 0, np.nan, b), index=getattr(a, 'index', None))
    return a / b


def _true_range(df):
    pc = df['close'].shift(1)
    return pd.concat([
        df['high'] - df['low'],
        (df['high'] - pc).abs(),
        (df['low'] - pc).abs(),
    ], axis=1).max(axis=1)


def _rolling_regression(y, n):
    """对最近 n 个点做 log 价格 ~ 时间 的 OLS, 返回 (斜率 t 值, R^2).

    用 sliding_window_view 一次性向量化, 比 rolling.apply 快一两个数量级。
    """
    v = y.to_numpy(dtype=float)
    m = len(v)
    t_out = np.full(m, np.nan)
    r2_out = np.full(m, np.nan)
    if m < n or n < 3:
        return pd.Series(t_out, index=y.index), pd.Series(r2_out, index=y.index)

    x = np.arange(n, dtype=float)
    x -= x.mean()
    sxx = (x * x).sum()

    win = np.lib.stride_tricks.sliding_window_view(v, n)      # (m-n+1, n)
    yb = win - win.mean(axis=1, keepdims=True)
    b = (yb * x).sum(axis=1) / sxx
    resid = yb - b[:, None] * x
    sse = (resid * resid).sum(axis=1)
    sst = (yb * yb).sum(axis=1)

    with np.errstate(divide='ignore', invalid='ignore'):
        se = np.sqrt(sse / (n - 2) / sxx)
        t = np.where(se > 0, b / se, np.nan)
        r2 = np.where(sst > 0, 1.0 - sse / sst, np.nan)

    t_out[n - 1:] = t
    r2_out[n - 1:] = r2
    return pd.Series(t_out, index=y.index), pd.Series(r2_out, index=y.index)


def _intraday_volume_baseline(vol, lookback_days=20):
    """同一 minute-of-day 的历史成交量中位数(已 shift(1) 防前视).

    分钟成交量有极强的日内 U 型季节性, 不做这一步的量能比较基本是噪声。
    日线及以上没有日内季节性, 退化为普通滚动中位数。
    """
    idx = vol.index
    if len(set(idx.time)) <= 1:
        return vol.shift(1).rolling(lookback_days, min_periods=3).median()
    tod = pd.Series(idx.time, index=idx)
    return vol.groupby(tod, group_keys=False).apply(
        lambda s: s.shift(1).rolling(lookback_days, min_periods=3).median())


def _estimate_multiplier(df):
    """从 total_turnover/(volume*典型价) 反推合约乘数, 用于算真实 VWAP。

    比查合约表稳: 不依赖外部映射, 也不怕品种改乘数。
    """
    if 'total_turnover' not in df.columns:
        return np.nan
    tp = (df['high'] + df['low'] + df['close']) / 3.0
    denom = (df['volume'] * tp).replace(0, np.nan)
    est = (df['total_turnover'] / denom).median()
    return float(est) if np.isfinite(est) and est > 0 else np.nan


def _trading_day(idx):
    """交易日标签: 夜盘(>=20:00)归到次一自然日, 与交易所的交易日口径一致。"""
    d = idx.normalize()
    return pd.Index(np.where(idx.hour >= 20, d + pd.Timedelta(days=1), d))


def _bars_per_day(df):
    """每个交易日的 bar 数中位数。"""
    idx = df.index if isinstance(df, pd.DataFrame) else df
    if len(idx) == 0:
        return np.nan
    return float(pd.Series(1, index=range(len(idx))).groupby(
        _trading_day(idx)).size().median())


def _has_night(df):
    """该标的是否有夜盘。接受 DataFrame 或 DatetimeIndex。"""
    idx = df.index if isinstance(df, (pd.DataFrame, pd.Series)) else df
    return any(h >= 21 or h <= 2 for h in set(idx.hour))


def _day_session(df):
    """只保留日盘 bar (08:00-16:00)。

    日盘是所有品种的公共时段: 有夜盘的和没夜盘的都在这段交易, 因此这是唯一能让
    全部标的落在同一个时钟上的做法。代价是丢掉夜盘信息, 夜盘的涨跌会并入次日开盘那根。
    """
    idx = df.index
    return df[(idx.hour >= 8) & (idx.hour < 16)]


def is_continuous(code):
    """是否主力连续/指数合约(RU88 / RU99 / RU888)。

    只有这类拼接序列才存在换月。具体合约(BU2609)没有换月概念:
    它的价格跳空是真实的隔夜跳空, 持仓量剧变是真实的增减仓, 都不能当噪声抹掉。
    """
    return bool(re.search(r'(88|99|888|889)$', str(code).upper()))


def _detect_rollover(df, k_price=8.0, oi_jump=0.50):
    """识别主力连续(XX88)的换月点。

    换月的特征是价格与持仓量**同时**换挡, 所以两条证据取交集:
      1. 价格相对自身波动的异常跳变 (|r| > k_price * sigma)
      2. 持仓量台阶 (|dOI|/OI > oi_jump) —— 换月时 OI 从旧主力水平跳到新主力水平

    取并集会严重误报(实测在具体合约上误判 33 处隔夜跳空为换月); 只有当新旧主力
    价差极小、价格那一条没触发时才漏报, 而那种情况本来也没有跳空需要回补。
    """
    r = np.log(df['close'].replace(0, np.nan)).diff()
    sd = r.rolling(200, min_periods=30).std()
    by_price = ((r.abs() > k_price * sd) & sd.notna()).fillna(False)

    if 'open_interest' not in df.columns:
        return pd.Series(False, index=df.index)
    oi = df['open_interest']
    by_oi = ((oi.diff().abs() / oi.shift(1).replace(0, np.nan)) > oi_jump).fillna(False)
    return (by_price & by_oi).fillna(False)


def _backadjust(df, roll):
    """按比例回补换月跳空, 使价格序列连续(panama / ratio adjustment)。

    做法: 换月那根的跳空比例 f = close_t / close_{t-1}, 把 t 之前的所有 OHLC 乘以 f。
    所有指标都建立在收益率与比值上, 绝对价位平移不影响结果。

    这与"把该根置 NaN 再 ffill"有本质区别: 后者只是把跳空推迟到下一根,
    跳空依然存在于序列里(已实测: r[t] 归零, 但 r[t+1] 原样承接了 +6.6% 的跳空)。
    """
    if not roll.any():
        return df
    df = df.copy()
    px = ['open', 'high', 'low', 'close']
    close = df['close']
    for ts in df.index[roll]:
        i = df.index.get_loc(ts)
        if i == 0:
            continue
        prev, cur = close.iloc[i - 1], close.iloc[i]
        if not (np.isfinite(prev) and np.isfinite(cur)) or prev <= 0 or cur <= 0:
            continue
        f = cur / prev
        if abs(np.log(f)) < 1e-9:
            continue
        df.iloc[:i, [df.columns.get_loc(c) for c in px]] *= f
        close = df['close']
    print('[clean] 换月/跳空回补 {} 处'.format(int(roll.sum())))
    return df


# ------------------------------------------------------------ 指标计算 ----

def compute_features(df, n=60, vol_lookback=20, rollover=None):
    """由 OHLCV+OI 算出全部强弱指标的时间序列。

    n        回看窗口(bar 数)
    rollover 布尔序列, 标记换月 bar; 这些 bar 的持仓量变化是台阶而非真实增减仓, 会被排除
    """
    o, h, l, c = df['open'], df['high'], df['low'], df['close']
    v = df['volume'] if 'volume' in df else pd.Series(np.nan, index=df.index)
    oi = df['open_interest'] if 'open_interest' in df else pd.Series(np.nan, index=df.index)
    to = df['total_turnover'] if 'total_turnover' in df else None
    mp = max(5, n // 3)      # rolling 的 min_periods

    out = pd.DataFrame(index=df.index)
    logc = np.log(c)
    r1 = logc.diff()
    sigma1 = r1.rolling(n, min_periods=mp).std()
    tr = _true_range(df)
    atr = _wilder(tr, n)
    rng = (h - l).replace(0, np.nan)          # 涨跌停 H==L 时置 NaN, 不参与

    # --- A 幅度 ------------------------------------------------------------
    disp = logc - logc.shift(n)
    out['ret'] = c / c.shift(n) - 1.0
    out['z_disp'] = _safe_div(disp, sigma1 * np.sqrt(n))   # 相对随机游走的 sigma 倍数
    out['atr_disp'] = _safe_div(c - c.shift(n), atr)

    # --- B 趋势质量 --------------------------------------------------------
    path = r1.abs().rolling(n, min_periods=mp).sum()
    out['er'] = _safe_div(disp.abs(), path)                # Kaufman 效率比 [0,1]
    out['er_signed'] = out['er'] * np.sign(disp)

    reg_t, r2 = _rolling_regression(logc.ffill().bfill(), n)
    out['reg_t'] = reg_t
    out['r2'] = r2

    up_move, dn_move = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up_move > dn_move) & (up_move > 0), up_move, 0.0), index=df.index)
    ndm = pd.Series(np.where((dn_move > up_move) & (dn_move > 0), dn_move, 0.0), index=df.index)
    pdi = 100 * _safe_div(_wilder(pdm, n), atr)
    ndi = 100 * _safe_div(_wilder(ndm, n), atr)
    di_sum = (pdi + ndi).replace(0, np.nan)
    out['di_diff'] = (pdi - ndi) / di_sum                  # [-1,1]
    out['adx'] = _wilder(100 * (pdi - ndi).abs() / di_sum, n)

    q = max(2, n // 10)
    out['vr'] = _safe_div(logc.diff(q).rolling(n, min_periods=mp).var(),
                          q * r1.rolling(n, min_periods=mp).var())

    park_var = np.log(h / l).pow(2) / (4 * np.log(2))
    sig_park = np.sqrt(park_var.rolling(n, min_periods=mp).mean())
    out['trendiness'] = _safe_div(sigma1, sig_park)

    # --- C 微观结构 --------------------------------------------------------
    clv = ((c - l) - (h - c)) / rng
    out['clv'] = clv.ewm(span=n, min_periods=mp).mean()
    out['body_eff'] = ((c - o).abs() / rng).rolling(n, min_periods=mp).mean()
    out['shadow_asym'] = (((np.minimum(o, c) - l) - (h - np.maximum(o, c))) / rng
                          ).rolling(n, min_periods=mp).mean()

    # 单根内 H/L 先后未知, 用"阳线先探低后走高"的启发式估推进(MFE)/逆行(MAE)
    is_up = c >= o
    mfe = pd.Series(np.where(is_up, h - o, o - l), index=df.index)
    mae = pd.Series(np.where(is_up, o - l, h - o), index=df.index)
    edge = np.sign(c - o) * _safe_div(mfe - mae, mfe + mae)
    out['mfe_mae_edge'] = edge.rolling(n, min_periods=mp).mean()

    # --- D 订单流代理 ------------------------------------------------------
    bvc_imb = pd.Series(2 * _norm_cdf(_safe_div(r1, sigma1).fillna(0.0)) - 1, index=df.index)
    vsum = v.rolling(n, min_periods=mp).sum()
    out['bvc'] = _safe_div((bvc_imb * v).rolling(n, min_periods=mp).sum(), vsum)
    out['cmf'] = _safe_div((clv.fillna(0.0) * v).rolling(n, min_periods=mp).sum(), vsum)

    mult = _estimate_multiplier(df)
    if to is not None and np.isfinite(mult):
        vwap = _safe_div(to.rolling(n, min_periods=mp).sum(), vsum * mult)
    else:                                   # 无成交额时退回典型价加权
        tp = (h + l + c) / 3.0
        vwap = _safe_div((tp * v).rolling(n, min_periods=mp).sum(), vsum)
    out['vwap_dev'] = _safe_div(c - vwap, atr)
    out['above_vwap'] = (c > vwap).where(vwap.notna()).rolling(n, min_periods=mp).mean()
    out['above_vwap_c'] = out['above_vwap'] * 2 - 1        # 居中到 [-1,1]

    # --- E 持仓量(期货独有) ------------------------------------------------
    d_oi = oi.diff()
    if rollover is not None and rollover.any():
        # 换月那根的 dOI 是"旧主力持仓 -> 新主力持仓"的台阶, 不是真实增减仓。
        # 必须置 NaN 而不是 0: 0 会被四象限读成"减仓", 同样是假信号。
        d_oi = d_oi.where(~rollover.reindex(df.index, fill_value=False))
    ok = d_oi.notna()
    v_ok = v.where(ok)                     # 分子分母用同一批 bar, 否则权重对不上
    vsum_ok = v_ok.rolling(n, min_periods=mp).sum()

    # V = 双开 + 双平 + 换手 ;  dOI = 双开 - 双平  =>  |dOI|/V 即新开仓占比的下界
    out['oir'] = _safe_div(d_oi.abs(), v).clip(0, 1).rolling(n, min_periods=mp).mean()
    # 价格方向用相对上一根的涨跌 C - preC(与 dOI 同口径, 都是相对上一根), 不用 C - O
    dc_sign = np.sign(c.diff())
    out['oi_signed'] = _safe_div((dc_sign * d_oi).rolling(n, min_periods=mp).sum(), vsum_ok)
    # 四象限: 价涨仓增 +1 / 价跌仓增 -1 / 价涨仓减 +0.3(空头回补) / 价跌仓减 -0.3(多头离场)
    quad = pd.Series(dc_sign * np.where(d_oi > 0, 1.0, 0.3), index=df.index).where(ok)
    out['quadrant'] = _safe_div((quad * v_ok).rolling(n, min_periods=mp).sum(), vsum_ok)
    out['oi_turn'] = _safe_div(oi, v).rolling(n, min_periods=mp).mean()
    # 每 1% 净增仓推动几个 ATR; 分母易接近 0, 仅作诊断, 不进合成分
    net_oi_pct = _safe_div(d_oi.rolling(n, min_periods=mp).sum(), oi.shift(n)) * 100
    out['push_eff'] = _safe_div(out['atr_disp'], net_oi_pct).clip(-50, 50)

    # --- F 流动性/参与度 ---------------------------------------------------
    base = _intraday_volume_baseline(v, vol_lookback)
    vol_ratio = _safe_div(v, base).replace(0, np.nan)   # 零成交那根不参与, 否则 log(0)
    out['vol_z'] = np.log(vol_ratio).rolling(n, min_periods=mp).mean()
    if to is not None:
        out['amihud'] = _safe_div(r1.abs(), to).rolling(n, min_periods=mp).mean() * 1e9
    else:
        out['amihud'] = np.nan

    # --- G 波动 ------------------------------------------------------------
    out['atr_pct'] = _safe_div(atr, c)
    dn_var = r1.clip(upper=0).pow(2).rolling(n, min_periods=mp).mean()
    up_var = r1.clip(lower=0).pow(2).rolling(n, min_periods=mp).mean()
    out['semivar_ratio'] = np.sqrt(_safe_div(dn_var, up_var))

    return out.replace([np.inf, -np.inf], np.nan)


# -------------------------------------------------------------- 标的池 ----

def load_sector_map(drop_aux=True):
    """从 all_infor.csv 读出 {板块名: [品种代码, ...]}, 只留仍在交易的品种。

    判活按**品种**聚合 maturity_date 而不是逐合约看 de_listed_date:
    后者有大量缺失, 会把 ER/WS/WT/ME/TC 这些十几年前就停掉的老品种放进来。
    """
    if not os.path.exists(INFO_CSV):
        raise SystemExit('缺少合约信息表 {}, 无法按板块取标的'.format(INFO_CSV))
    info = pd.read_csv(INFO_CSV, encoding='utf-8-sig')
    info = info.dropna(subset=['industry_name', 'underlying_symbol'])
    info['underlying_symbol'] = info['underlying_symbol'].astype(str).str.upper()

    today = pd.Timestamp(dt.date.today())
    mat = pd.to_datetime(info['maturity_date'], errors='coerce')
    last_mat = mat.groupby(info['underlying_symbol']).max()
    alive = set(last_mat[last_mat >= today].index)
    if drop_aux:            # L_F / PP_F / V_F 这类夜盘辅助代码没有独立的连续行情
        alive = {s for s in alive if '_' not in s}
    if not alive:
        print('[warn] all_infor.csv 快照过旧(最晚到期 {}), 按板块取标的可能不准'.format(
            mat.max()))
        alive = set(info['underlying_symbol'])

    out = {}
    for sector, g in info[info['underlying_symbol'].isin(alive)].groupby('industry_name'):
        syms = sorted(set(g['underlying_symbol']))
        if syms:
            out[str(sector)] = syms
    return out


def get_dominant_map(symbol, start, end, rule=1, rank=1):
    """取品种每日的主力合约表 (rqdatac.futures.get_dominant), 带本地缓存。

    rule=1 是新规则, 避免主力在两个合约间反复抖动切换; rank=1 主力, 2 次主力。
    返回 Series: 交易日 -> 合约代码; 取不到时返回 None(调用方退回 XX88)。
    """
    symbol = str(symbol).upper()
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, 'dominant_{}_r{}k{}.pickle'.format(symbol, rule, rank))

    need_start = pd.Timestamp(start)
    need_end = min(pd.Timestamp(end), pd.Timestamp(dt.date.today()))
    if os.path.exists(path):
        try:
            cached = pd.read_pickle(path)
            if (cached is not None and not cached.empty
                    and cached.index.min() <= need_start and cached.index.max() >= need_end):
                return cached
        except Exception as e:
            print('[warn] {} 主力表缓存读取失败: {}'.format(symbol, e))

    try:
        _init_rq()
        import rqdatac
        ser = rqdatac.futures.get_dominant(
            underlying_symbol=symbol,
            start_date=(need_start - pd.Timedelta(days=400)).strftime('%Y%m%d'),
            end_date=need_end.strftime('%Y%m%d'), rule=rule, rank=rank)
    except Exception as e:
        print('[warn] {} 取主力表失败({}), 退回 {}{}'.format(symbol, e, symbol, '88'))
        return None
    if ser is None or len(ser) == 0:
        print('[warn] {} 主力表为空, 退回 {}88'.format(symbol, symbol))
        return None
    ser = pd.Series(ser)
    ser.index = pd.to_datetime(ser.index)
    ser = ser.sort_index().astype(str).str.upper()
    ser.to_pickle(path)
    print('[source] {} 主力表已缓存 {}  {} -> {}'.format(
        symbol, path, ser.index.min().date(), ser.index.max().date()))
    return ser


def pick_contract(symbol, start, end, window, freq, dominant='88', rule=1, rank=1):
    """决定该品种用哪个合约参与横截面比较。

    窗口内若发生过主力切换, XX88 的 bar 里就混有"前一个主力"的成交量与持仓量 ——
    价格可以靠比例回补接上, 但**量和仓接不上**, 它们本就属于两个不同的合约。
    这种情况直接改用截面日的实际主力合约(如 RB2601): 该合约在换月前也一直在交易,
    有自己完全连续的 OHLCV+OI, 从源头上就不存在拼接问题。

    返回 (合约代码, 说明)。
    """
    dmap = get_dominant_map(symbol, start, end, rule, rank)
    if dmap is None or dmap.empty:
        return symbol + dominant, None

    span = dmap.loc[:pd.Timestamp(end)]
    if span.empty:
        return symbol + dominant, None
    current = span.iloc[-1]

    # 窗口覆盖多少个交易日: bar 数按"无夜盘"折算(每日 bar 更少 -> 天数估得更大), 偏保守
    if isinstance(window, str) and re.fullmatch(r'\d+(?:\.\d+)?\s*d', window.strip().lower()):
        win_days = float(re.findall(r'[\d.]+', window)[0])
    elif freq.endswith('m'):
        win_days = int(window) / max(1.0, 4 * 60 / max(1, int(freq[:-1])))
    else:
        win_days = float(window)
    win_days = max(1, int(np.ceil(win_days)) + 1)

    recent = span.tail(win_days)
    if recent.nunique() <= 1:
        return symbol + dominant, None
    return current, '窗口内换过主力({} 个合约: {}), 改用截面日实际主力'.format(
        recent.nunique(), ' -> '.join(dict.fromkeys(recent.tolist())))


def resolve_codes(tokens, dominant='88'):
    """品种字母 -> 主力连续合约; 已带数字的原样返回(大写)。"""
    codes = []
    for tok in tokens:
        t = str(tok).strip().upper()
        if not t:
            continue
        codes.append(t if _CODE_TAIL_RE.search(t) else t + dominant)
    # 去重保序
    seen, uniq = set(), []
    for c in codes:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


def _pad_days(freq, window, vol_lookback):
    """起始日要往前留多少日历日: 既要够 window 根 bar, 也要够 vol_lookback 个交易日的量能基准。"""
    if freq.endswith('m'):
        minutes = max(1, int(freq[:-1]))
        per_day = max(1, int(round(8 * 60 / minutes)))      # 国内期货含夜盘约 8 小时/日
        need_days = int(np.ceil(window * 2.0 / per_day))
    else:
        need_days = window * 2
    trading_days = max(need_days, vol_lookback) + 10
    return int(trading_days * 1.6)                          # 交易日 -> 日历日


def parse_window(spec, df):
    """窗口写法: '60' = 60 根 bar; '3d' = 3 个交易日(按该品种自己的 bar/日换算)。

    板块内夜盘结构往往不一致(实测 BU 有夜盘 345 bar/日, EC 无夜盘 225 bar/日, 差 1.53 倍),
    同样的"60 根"覆盖的物理时长能差 50% 以上, 横截面就不可比了。
    用 '3d' 让每个品种覆盖同样多的交易日, 才是同一把尺子。
    """
    s = str(spec).strip().lower()
    if re.fullmatch(r'\d+', s):
        return int(s)
    m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*d', s)
    if not m:
        raise ValueError('无法识别的 window: {} (用 60 表示 60 根, 或 3d 表示 3 个交易日)'.format(spec))
    bpd = _bars_per_day(df)
    if not np.isfinite(bpd) or bpd <= 0:
        raise ValueError('无法估计每日 bar 数')
    return max(5, int(round(float(m.group(1)) * bpd)))


def _check_session_mix(bars, session):
    """板块内夜盘结构不一致时给出警告 —— 这是横截面比较最隐蔽的坑。"""
    if session == 'day' or len(bars) < 2:
        return
    night = {c: _has_night(b.index) for c, b in bars.items() if not b.empty}
    bpd = {c: _bars_per_day(b) for c, b in bars.items() if not b.empty}
    if not night or len(set(night.values())) < 2:
        return
    yes = [c for c, x in night.items() if x]
    no = [c for c, x in night.items() if not x]
    lo, hi = min(bpd.values()), max(bpd.values())
    print('[warn] 标的组夜盘结构不一致 —— 有夜盘: {} | 无夜盘: {}'.format(
        ' '.join(yes), ' '.join(no)))
    print('       每日 bar 数 {:.0f} ~ {:.0f} (差 {:.2f} 倍), 固定 bar 数的窗口覆盖时长不同, '
          '横截面可比性受损。'.format(lo, hi, hi / max(lo, 1)))
    print('       建议: --session day 只用公共日盘时段, 或 --window 3d 按交易日折算窗口。')


def resolve_universe(tokens, dominant, start, end, window, freq,
                     use_map=True, rule=1, rank=1):
    """把命令行 token 解析成最终参与比较的合约代码, 返回 (codes, 替换说明)。

    裸品种默认走 XX88; 开启主力表时, 窗口内换过主力的品种改用截面日的实际主力合约。
    带数字的 token 是具体合约, 原样使用。
    """
    codes, notes = [], {}
    for tok in tokens:
        t = str(tok).strip().upper()
        if not t:
            continue
        if _CODE_TAIL_RE.search(t):
            codes.append(t)
            continue
        if use_map:
            code, note = pick_contract(t, start, end, window, freq, dominant, rule, rank)
        else:
            code, note = t + dominant, None
        codes.append(code)
        if note:
            notes[code] = '{} -> {}  ({})'.format(t + dominant, code, note)
    seen, uniq = set(), []
    for c in codes:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq, notes


def _prepare_bars(raw, freq, start, end, window, vol_lookback, session):
    """把原始行情切到计算区间并定出窗口长度, 返回 (df, n)。"""
    win_guess = window if isinstance(window, int) else 60
    pad_start = (dt.datetime.strptime(start, '%Y%m%d').date()
                 - dt.timedelta(days=_pad_days(freq, win_guess, vol_lookback))
                 ).strftime('%Y%m%d')
    df = _slice(raw, pad_start, end).dropna(subset=['close'])
    if session == 'day':
        df = _day_session(df)
    return df, parse_window(window, df)


def _actual_dominant(df, n):
    """看实际参与计算的最后 n 根 bar, 若跨了换月则返回截面时刻的真实主力合约代码。

    米筐在 XX88 行情里直接给了 dominant_id(每根 bar 属于哪个实际合约), bar 级精确,
    比任何启发式都可靠 —— 实测启发式(价格跳变 AND 持仓量台阶)对真实换月漏报:
    RB 在 2026-08-31 21:30 换月, 价格只跳 1.36%(未超 8*sigma), |dOI|/OI 只有 0.33(未超阈值)。
    """
    if 'dominant_id' not in df.columns:
        return None
    win = df['dominant_id'].tail(n).dropna().astype(str)
    if win.empty or win.nunique() <= 1:
        return None
    return win.iloc[-1]


def load_panel(codes, freq, start, end, window, vol_lookback,
               adjust=True, session='all'):
    """下载并计算每个标的的指标序列。

    window 可以是 bar 数(60)或交易日('3d'); 后者对每个品种按自己的 bar/日单独换算。
    session='day' 只保留日盘, 让夜盘结构不同的品种落在同一个时钟上。
    返回 (features, bars, failed, windows)。
    """
    feats, bars, failed, windows = {}, {}, [], {}
    for code in codes:
        try:
            raw = _ensure_data(code, freq, start, end)
        except Exception as e:
            print('[skip] {} 取数失败: {}'.format(code, e))
            failed.append((code, str(e)))
            continue
        need = ['open', 'high', 'low', 'close']
        if any(c not in raw.columns for c in need):
            print('[skip] {} 缺少 OHLC 字段'.format(code))
            failed.append((code, 'missing OHLC'))
            continue
        try:
            df, n = _prepare_bars(raw, freq, start, end, window, vol_lookback, session)
        except ValueError as e:
            print('[skip] {} {}'.format(code, e))
            failed.append((code, str(e)))
            continue

        # 窗口跨了换月 -> 换成截面时刻的实际主力合约。它换月前也一直在交易,
        # 有自己完全连续的 OHLCV+OI; 而 XX88 的量与仓分属两个合约, 回补也接不上。
        if adjust and is_continuous(code):
            actual = _actual_dominant(df, n)
            if actual and actual != code:
                try:
                    raw2 = _ensure_data(actual, freq, start, end)
                    df2, n2 = _prepare_bars(raw2, freq, start, end,
                                            window, vol_lookback, session)
                    if len(df2) >= n2 + 5:
                        print('[dominant] {} 窗口内换过主力 -> 改用 {}'.format(code, actual))
                        print('           注意: 该合约成为主力前成交量/持仓基数低, '
                              'vol_z 与 oir 会偏高, 是主力切换的机械效应而非资金涌入')
                        code, df, n = actual, df2, n2
                    else:
                        print('[warn] {} 上市太晚样本不足({} 根), 仍用 {} 并回补'.format(
                            actual, len(df2), code))
                except Exception as e:
                    print('[warn] {} 取数失败({}), 仍用 {} 并回补'.format(actual, e, code))

        if len(df) < n + 5:
            print('[skip] {} 样本不足: {} 根 < {}'.format(code, len(df), n + 5))
            failed.append((code, 'too few bars: {}'.format(len(df))))
            continue

        roll = None
        if adjust and is_continuous(code):      # 仍是拼接序列才需要回补
            roll = _detect_rollover(df)
            if 'dominant_id' in df.columns:     # 有 dominant_id 就用它, 精确到 bar
                did = df['dominant_id'].astype(str)
                roll = (did != did.shift(1)) & did.shift(1).notna()
            if roll.any():
                df = _backadjust(df, roll)
        f = compute_features(df, n=n, vol_lookback=vol_lookback, rollover=roll)
        f = _slice(f, start, end)
        if f.dropna(how='all').empty:
            print('[skip] {} 区间内无有效指标'.format(code))
            failed.append((code, 'no valid features in range'))
            continue
        feats[code] = f
        bars[code] = _slice(df, start, end)
        windows[code] = n
        print('[ok]   {} 指标就绪  bars={}  window={} 根 ({:.1f} 交易日)  最新={}'.format(
            code, len(f), n, n / max(_bars_per_day(df), 1), f.dropna(how='all').index[-1]))

    _check_session_mix(bars, session)
    return feats, bars, failed, windows


def filter_illiquid(feats, bars, window, min_frac=0.01):
    """剔除截面附近几乎没有成交的僵尸合约(临近交割/停牌)。

    这类标的的量仓类指标全是 0 或 NaN, 留在池子里会凭空占掉一个排名位。
    """
    dropped = []
    if not feats or min_frac <= 0:
        return feats, bars, dropped
    vol = {}
    for code in list(feats):
        b = bars.get(code)
        if b is None or b.empty or 'volume' not in b.columns:
            vol[code] = 0.0
        else:
            n = window.get(code, 60) if isinstance(window, dict) else window
            vol[code] = float(b['volume'].tail(n).mean())
    finite = [v for v in vol.values() if np.isfinite(v) and v > 0]
    med = float(np.median(finite)) if finite else 0.0
    for code, v in vol.items():
        if not np.isfinite(v) or v <= 0 or (med > 0 and v < med * min_frac):
            dropped.append((code, '流动性不足: 末段均量 {:.0f} vs 板块中位 {:.0f}'.format(v, med)))
    for code, _ in dropped:
        feats.pop(code, None)
        bars.pop(code, None)
    if dropped:
        print('[filter] 剔除 {} 个僵尸/低流动性标的: {}'.format(
            len(dropped), ', '.join(c for c, _ in dropped)))
    return feats, bars, dropped


# ------------------------------------------------------- 横截面与合成 ----

def _common_asof(feats):
    """各标的最后一个有效截面时间的**最小值**。

    横截面比较必须落在同一时刻: 取各自最新会让 A 停在 9/1、B 停在 9/14, 这种表没法比。
    """
    last = {}
    for code, f in feats.items():
        g = f.dropna(subset=['z_disp'])
        if not g.empty:
            last[code] = g.index[-1]
    if not last:
        return None, {}
    return min(last.values()), last


def snapshot(feats, asof=None):
    """取各标的在 asof 之前最后一个有效指标截面, 返回 DataFrame。

    asof 为 None 时自动取各标的共同覆盖的最晚时刻(见 _common_asof), 而不是各自最新。
    """
    if asof is not None and re.fullmatch(r'\d{8}', str(asof)):
        asof = pd.Timestamp(str(asof)) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
    if asof is None:
        asof, last = _common_asof(feats)
        stale = {c: t for c, t in last.items() if t > asof}
        if stale:
            print('[align] 截面对齐到 {}; 以下标的数据更新到更晚但被截断: {}'.format(
                asof, ', '.join('{}@{}'.format(c, t) for c, t in sorted(stale.items()))))
    asof = pd.Timestamp(asof)

    rows, stamps = {}, {}
    for code, f in feats.items():
        g = f.loc[:asof]
        g2 = g.dropna(subset=['z_disp'])
        g = g2 if not g2.empty else g.dropna(how='all')
        if g.empty:
            print('[skip] {} 在截面时刻 {} 之前无有效指标'.format(code, asof))
            continue
        rows[code] = g.iloc[-1]
        stamps[code] = g.index[-1]
    table = pd.DataFrame(rows).T
    table = table.reindex(columns=[c for c in FEATURE_COLS if c in table.columns])
    table.insert(0, 'asof', pd.Series(stamps))

    lag = (asof - table['asof']).dt.total_seconds() / 60.0
    behind = lag[lag > 0]
    if not behind.empty:
        print('[align] 截面 {}; 以下标的最近有效值偏早(分钟): {}'.format(
            asof, ', '.join('{}={:.0f}'.format(c, m) for c, m in behind.items())))
    return table


def self_percentile(feats, table, cols):
    """每项指标在**自身历史**分布中的分位(0~1), 用于区分相对强与绝对强。"""
    pct = pd.DataFrame(index=table.index, columns=cols, dtype=float)
    for code in table.index:
        f = feats[code]
        for col in cols:
            if col not in f.columns:
                continue
            cur = table.at[code, col]
            hist = f[col].dropna()
            if pd.isna(cur) or hist.empty:
                continue
            pct.at[code, col] = float((hist <= cur).mean())
    return pct


def _cross_normalize(s, how='rank'):
    """把一列横截面值映射到 [-1,1]。rank: 分位排名; z: z-score 后 tanh。"""
    v = s.astype(float)
    ok = v.notna()
    out = pd.Series(np.nan, index=v.index, dtype=float)
    if ok.sum() == 0:
        return out
    if ok.sum() == 1:
        out[ok] = 0.0
        return out
    if how == 'z':
        sd = v[ok].std(ddof=0)
        z = (v[ok] - v[ok].mean()) / sd if sd > 0 else v[ok] * 0.0
        out[ok] = np.tanh(z)
    else:
        # 名次 1..n 线性映射到 [-1, +1]: 最弱 -1, 最强 +1, 中位 0。
        # 不能用 pct rank 直接居中 —— pct 落在 (0,1], 最强那端会超出 +1 被 clip,
        # 结果最弱只到 -(n-2)/(n-1) 而最强是 +1, 既偏多又压缩了头部的区分度。
        n = ok.sum()
        i = v[ok].rank(method='average', pct=True) * n      # 1..n
        out[ok] = 2.0 * (i - 1.0) / (n - 1.0) - 1.0
    return out.clip(-1, 1)


def composite(table, how='rank', weights=None):
    """横截面合成强弱分, 返回 (score -100~100, 各项归一化后的明细)。"""
    weights = weights or COMPOSITE_WEIGHTS
    norm = pd.DataFrame(index=table.index, dtype=float)
    for col in weights:
        if col in table.columns:
            norm[col] = _cross_normalize(table[col], how)
    w = pd.Series({c: weights[c] for c in norm.columns}, dtype=float)
    valid_w = norm.notna().mul(w, axis=1).sum(axis=1)        # 按实际可用项重新归一
    score = norm.mul(w, axis=1).sum(axis=1, min_count=1) / valid_w.replace(0, np.nan)
    return (score * 100).round(1), norm


def dimension_scores(table, how='rank'):
    """各维度单独的横截面得分(-1~1), 用于热力图。"""
    out = pd.DataFrame(index=table.index, dtype=float)
    for name, cols in DIMENSIONS:
        use = [c for c in cols if c in table.columns]
        if not use:
            continue
        parts = pd.concat([_cross_normalize(table[c], how) for c in use], axis=1)
        out[name] = parts.mean(axis=1)
    return out


def build_report(feats, asof=None, how='rank'):
    """横截面快照 + 合成分 + 维度分 + 自身历史分位, 打包成一个 DataFrame。"""
    table = snapshot(feats, asof)
    if table.empty:
        raise SystemExit('没有任何标的产出有效指标')
    score, norm = composite(table, how)
    dims = dimension_scores(table, how)
    pct = self_percentile(feats, table, list(COMPOSITE_WEIGHTS))
    # 自身历史分位的加权均值 -> 绝对强弱(0~100), 与板块内相对强弱并列看
    w = pd.Series(COMPOSITE_WEIGHTS, dtype=float).reindex(pct.columns)
    abs_score = (pct.mul(w, axis=1).sum(axis=1, min_count=1)
                 / pct.notna().mul(w, axis=1).sum(axis=1).replace(0, np.nan) * 100).round(1)

    rep = pd.DataFrame(index=table.index)
    rep['asof'] = table['asof']
    rep['强弱分'] = score
    rep['绝对分位'] = abs_score
    rep['排名'] = score.rank(ascending=False, method='min').astype('Int64')
    for name in dims.columns:
        rep['D:' + name] = dims[name].round(2)
    for col in table.columns:
        if col == 'asof':
            continue
        rep[col] = pd.to_numeric(table[col], errors='coerce')
    rep = rep.sort_values('强弱分', ascending=False)
    return rep, norm, dims, pct


# ------------------------------------------------------------ 展示输出 ----

def _state_note(rep, freq='30m'):
    """用方差比/趋势度给出"当前该顺势还是逆势读这张表"的提示。

    注意: 分钟级 VR 会被买卖价差跳动(bid-ask bounce)的负自相关系统性压低,
    所以高频下的判读阈值要比 1.0 低, 这里对分钟线用 0.8/1.0, 日线以上用 0.95/1.05。
    """
    vr = pd.to_numeric(rep.get('vr'), errors='coerce').median()
    tn = pd.to_numeric(rep.get('trendiness'), errors='coerce').median()
    if pd.isna(vr):
        return '状态: 方差比不可得'
    lo, hi = (0.80, 1.00) if str(freq).endswith('m') else (0.95, 1.05)
    if vr > hi:
        mode = '动量占优, 强弱分顺着用(强者恒强)'
    elif vr < lo:
        mode = '均值回复占优, 强弱分更适合做反向配对(强空弱多)'
    else:
        mode = '接近随机游走, 强弱分的持续性弱, 谨慎外推'
    tn_txt = '{:.2f}'.format(tn) if np.isfinite(tn) else 'NA'
    return ('状态: 板块中位 VR={:.2f} (本周期判读阈值 {:.2f}/{:.2f}) / 趋势度={} -> {}'
            .format(vr, lo, hi, tn_txt, mode))


def _window_label(window):
    """'60' -> '60bar', '3d' -> '3d(交易日)'。"""
    w = str(window).strip()
    return w + 'bar' if w.isdigit() else w + '(交易日)'


def print_report(rep, tag, freq, window, how, failed):
    cols_main = ['强弱分', '绝对分位', '排名'] + [c for c in rep.columns if c.startswith('D:')]
    print('\n' + '=' * 92)
    print('板块/组合强弱榜  {}   freq={}  window={}  横截面归一={}'.format(
        tag, freq, _window_label(window), how))
    print('截面时间: {}'.format(rep['asof'].max()))
    print('=' * 92)
    with pd.option_context('display.width', 200, 'display.max_columns', 50):
        print(rep[cols_main].to_string())
        print('\n--- 关键原始指标 ---')
        key = ['z_disp', 'atr_disp', 'er', 'reg_t', 'di_diff', 'clv', 'bvc', 'cmf',
               'oir', 'oi_signed', 'quadrant', 'above_vwap', 'vol_z', 'atr_pct', 'vr']
        disp = rep[[c for c in key if c in rep.columns]].copy()
        if 'atr_pct' in disp:           # ATR/C 量级在 1e-3, 换成 % 才看得见
            disp['atr_pct'] = disp['atr_pct'] * 100
            disp = disp.rename(columns={'atr_pct': 'atr_pct%'})
        print(disp.round(3).to_string())
    print('\n' + _state_note(rep, freq))
    strong, weak = rep.index[0], rep.index[-1]
    print('最强: {} ({:.1f})   最弱: {} ({:.1f})   多空配对建议: 多 {} / 空 {}'.format(
        strong, rep.at[strong, '强弱分'], weak, rep.at[weak, '强弱分'], strong, weak))
    hi_oir = pd.to_numeric(rep['oir'], errors='coerce').dropna()
    if not hi_oir.empty:
        thr = hi_oir.quantile(0.8)
        conf = [c for c in rep.index
                if abs(rep.at[c, '强弱分']) >= 40 and rep.at[c, 'oir'] >= thr]
        print('新资金确认(|强弱分|>=40 且开平强度 oir 在板块前 20%): {}'.format(
            ', '.join(conf) if conf else '无'))
    if failed:
        print('\n[warn] 以下标的被跳过: {}'.format(
            ', '.join('{}({})'.format(c, m) for c, m in failed)))


def plot_report(rep, dims, tag, freq, start, end, window):
    """左: 强弱分横向条形 + 绝对分位; 右: 维度得分热力图。"""
    codes = list(rep.index)
    n = len(codes)
    fig, axes = plt.subplots(
        1, 2, figsize=(max(11, 6 + 0.55 * len(dims.columns) * 2), max(4.0, 0.42 * n + 2.2)),
        gridspec_kw={'width_ratios': [1.25, 1.0]})
    ax1, ax2 = axes

    score = rep['强弱分'].astype(float)
    y = np.arange(n)[::-1]
    colors = [UP_COLOR if s >= 0 else DOWN_COLOR for s in score]
    ax1.barh(y, score.to_numpy(), color=colors, alpha=0.85, height=0.62)
    ax1.set_yticks(y)
    ax1.set_yticklabels(codes)
    ax1.axvline(0, color='#333', lw=0.8)
    ax1.set_xlim(-105, 105)
    ax1.set_xlabel('板块内横截面强弱分 (-100 ~ +100)')
    ax1.grid(axis='x', alpha=0.3)
    for yi, (s, a) in zip(y, zip(score, rep['绝对分位'].astype(float))):
        ax1.text(s + (3 if s >= 0 else -3), yi, '{:.0f}'.format(s),
                 va='center', ha='left' if s >= 0 else 'right', fontsize=8)
        if np.isfinite(a):   # 自身历史分位画成灰点, 看"相对强"是否也"绝对强"
            ax1.plot((a - 50) * 2, yi, 'o', color='#555', ms=4, zorder=3)
    ax1.set_title('强弱榜  (灰点 = 自身历史分位, 居中映射)')

    d = dims.reindex(codes)
    im = ax2.imshow(d.to_numpy(dtype=float), cmap='RdYlGn_r', vmin=-1, vmax=1, aspect='auto')
    ax2.set_xticks(range(len(d.columns)))
    ax2.set_xticklabels(d.columns, rotation=30, ha='right')
    ax2.set_yticks(range(n))
    ax2.set_yticklabels(codes)
    for i in range(n):
        for j in range(len(d.columns)):
            val = d.iat[i, j]
            if np.isfinite(val):
                ax2.text(j, i, '{:.2f}'.format(val), ha='center', va='center', fontsize=7.5)
    ax2.set_title('维度得分 (红强绿弱)')
    fig.colorbar(im, ax=ax2, fraction=0.035, pad=0.02)

    fig.suptitle('{}  强弱横截面  freq={}  window={}  {} -> {}'.format(
        tag, freq, _window_label(window), start, end), fontsize=12)
    fig.tight_layout(rect=(0, 0, 1, 0.95))

    charts_dir = os.path.join(PROJECT_DIR, 'charts')
    os.makedirs(charts_dir, exist_ok=True)
    path = os.path.join(charts_dir, 'strength_{}_{}_{}_{}.png'.format(tag, freq, start, end))
    plt.savefig(path, dpi=150, bbox_inches='tight')
    print('[chart] 已保存 {}'.format(path))
    return path


class _Tee:
    """把 stdout 同时抄一份到内存, 供最后写 txt 报告。"""

    def __init__(self, stream):
        self.stream = stream
        self.buf = []

    def write(self, s):
        self.buf.append(s)
        return self.stream.write(s)

    def flush(self):
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


# 逐标的的取数/清洗流水, 不进 txt 报告
_LOG_NOISE = ('[source]', '[clean]', '[ok]', '[data]', '[chart]')


def _command_line(argv):
    def q(t):
        return '"{}"'.format(t) if (not t or re.search(r'[\s"\'$;&|]', t)) else t
    return ' '.join(['python', 'strength.py'] + [q(t) for t in argv])


def save_text_report(log_text, argv, path):
    lines, skip_cont = [], False
    for ln in log_text.splitlines():
        if ln.startswith(_LOG_NOISE):
            skip_cont = True
            continue
        if skip_cont and ln.startswith(' ') and ln.strip():
            continue        # 噪声行的缩进续行
        skip_cont = False
        lines.append(ln)
    while lines and not lines[0].strip():
        lines.pop(0)
    header = ['调用命令: ' + _command_line(argv),
              '生成时间: ' + dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
              '']
    with open(path, 'w', encoding='utf-8-sig') as f:
        f.write('\n'.join(header + lines).rstrip() + '\n')
    return path


# ------------------------------------------------- 大K线预警(--pillar) ----

BIGBAR_SENT = os.path.join(OUT_DIR, 'bigbar_sent.json')   # 已发过的预警, 防止定时任务重复发


def _freq_minutes(freq):
    f = normalize_freq(freq)
    if not f.endswith('m'):
        raise SystemExit('大K线预警只支持分钟周期, 收到 {}'.format(freq))
    return int(f[:-1])


def resample_bars(df, base, freq):
    """把下载周期(如 10m)的 K 线合并成目标周期(如 30m)。

    按时钟对齐分桶: 每根小 bar 的时间戳(米筐为 bar 结束时间)向上取整到目标周期, 同桶合并,
    新 bar 的时间戳取桶内最后一根小 bar 的时间。休盘处自然断开(10:15 单独成一根, 13:30-14:00
    成一根), 已实测与米筐直接给的 30m 线逐根完全一致(CU88/AL88/BU2611/BU2701, OHLCV+OI 误差 0)。
    另加 bar_start 列 = 该 bar 的开始时间(第一根小 bar 的结束时间 - 下载周期)。
    """
    bm, fm = _freq_minutes(base), _freq_minutes(freq)
    if fm % bm:
        raise SystemExit('--freq {} 不是 --download {} 的整数倍, 无法合并'.format(freq, base))
    ts = df.index.to_series()
    key = df.index if fm == bm else df.index.ceil('{}min'.format(fm))
    agg = {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last'}
    for c in ('volume', 'total_turnover'):
        if c in df.columns:
            agg[c] = 'sum'
    for c in ('open_interest', 'dominant_id'):
        if c in df.columns:
            agg[c] = 'last'
    g = df.groupby(key, sort=True)
    out = g.agg(agg)
    out.index = pd.DatetimeIndex(ts.groupby(key).last().to_numpy())
    out['bar_start'] = pd.DatetimeIndex(ts.groupby(key).first().to_numpy()) - pd.Timedelta(minutes=bm)
    if 'dominant_id' in df.columns:     # 桶内跨了换月(XX88 拼接点), 实体是两个合约拼的, 不可信
        out['mixed'] = (df['dominant_id'].astype(str).groupby(key).nunique() > 1).to_numpy()
    return out


def _span_bars(spec, freq, bpd):
    """'3h' / '90m' -> 按交易时长折算的 bar 数; '1d' -> 交易日 * 每日 bar 数; '6' -> 6 根。"""
    s = str(spec).strip().lower()
    if re.fullmatch(r'\d+', s):
        return max(1, int(s))
    m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(h|m|min|d)', s)
    if not m:
        raise SystemExit('无法识别的 --recent: {} (如 3h / 90m / 1d / 6)'.format(spec))
    val, unit = float(m.group(1)), m.group(2)
    if unit == 'd':
        return max(1, int(round(val * bpd)))
    minutes = val * 60 if unit == 'h' else val
    return max(1, int(np.ceil(minutes / _freq_minutes(freq))))


def _window_days(window, freq):
    """窗口大约覆盖多少个交易日, 只用于决定取数起点(按无夜盘折算, 偏保守)。"""
    s = str(window).strip().lower()
    m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*d', s)
    if m:
        return float(m.group(1))
    return int(s) / max(1.0, 225.0 / _freq_minutes(freq))


def _expand_pillar(tokens):
    """--pillar 的每个词: 板块名(化工) -> 板块内全部品种; 其余当品种/合约原样用。"""
    out, sectors = [], None
    for tok in tokens:
        t = str(tok).strip()
        if not t:
            continue
        if not re.fullmatch(r'[A-Za-z]+\d*', t):
            sectors = sectors if sectors is not None else load_sector_map()
            if t not in sectors:
                raise SystemExit('未知板块 {}; 可用: {}'.format(t, ' '.join(sorted(sectors))))
            out += sectors[t]
        else:
            out.append(t)
    return out


def _load_merged(code, base, freq, start, end):
    raw = _ensure_data(code, base, start, end)
    if any(c not in raw.columns for c in ('open', 'high', 'low', 'close')):
        raise ValueError('缺少 OHLC 字段')
    df = _slice(raw, start, end).dropna(subset=['open', 'close'])
    if df.empty:
        raise ValueError('区间内无数据')
    bars = resample_bars(df, base, freq)
    # 当前时钟桶还未结束时，最后一根合并线的最高价仍可能变化。
    if bars.index[-1].ceil(f'{_freq_minutes(freq)}min') > pd.Timestamp.now():
        bars = bars.iloc[:-1]
    return bars


def find_big_bars(bars, n, recent, vs='all', *, pair=False, mid=0):
    """在最近 recent 根内完成确认的大K线。mid 指信号之后最高价不得超过中点的根数。

    pair=True 时两次同向大K线都须在最新 n 根内，仅对第二次做可选的中点确认。
    vs='all'      与前 n 根所有 K 线比
    vs='opposite' 只与前 n 根里方向相反的 K 线比(上涨比最大下跌, 下跌比最大上涨)
    返回命中的 bar 列表(时间先后), 每项为 dict。
    """
    close = bars['close'].astype(float)
    body = close.diff()
    mixed = bars['mixed'] if 'mixed' in bars.columns else pd.Series(False, index=bars.index)
    if 'dominant_id' in bars.columns:   # 与上一根不是同一合约(XX88 换月拼接点), 前收不可比
        did = bars['dominant_id'].astype(str)
        mixed = mixed.astype(bool) | (did != did.shift()).to_numpy()
    hits = []
    # recent 按确认时点计算，mid=0 时信号本身即为确认线。
    end = len(bars) - mid
    # 双信号的窗口锚定最新行情，recent 和 mid 都不能将第一根的范围向前延伸。
    start = max(n + 1, len(bars) - n) if pair else max(n, end - recent)
    previous = {}
    for i in range(start, end):
        b = body.iloc[i]
        if mixed.iloc[i]:
            previous.clear()
            continue
        if not np.isfinite(b) or b == 0:
            continue
        look = body.iloc[i - n:i][~mixed.iloc[i - n:i].to_numpy()]
        if vs == 'opposite':
            look = look[np.sign(look) == -np.sign(b)]
        ref = float(look.abs().max()) if not look.empty else 0.0
        if abs(b) > ref:
            hit = dict(i=i, time=bars.index[i], start=bars['bar_start'].iloc[i], body=b, ref=ref)
            if pair:
                first = previous.get(b > 0)
                previous[b > 0] = (bars.index[i], b)
                if i < end - recent or first is None:
                    continue
                hit.update(first_time=first[0], first_body=first[1])
            if mid:
                follow = slice(i + 1, i + 1 + mid)
                highs = bars['high'].iloc[follow]
                midpoint = (close.iloc[i - 1] + close.iloc[i]) / 2
                if mixed.iloc[follow].any() or highs.isna().any() or not (highs <= midpoint).all():
                    continue
            hits.append(hit)
    return hits


def _load_sent():
    import json
    try:
        with open(BIGBAR_SENT, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_sent(sent):
    import json
    os.makedirs(OUT_DIR, exist_ok=True)
    cutoff = (dt.datetime.now() - dt.timedelta(days=30)).strftime('%Y-%m-%d')
    sent = {k: v for k, v in sent.items() if v >= cutoff}       # 只留最近 30 天
    with open(BIGBAR_SENT, 'w', encoding='utf-8') as f:
        json.dump(sent, f, ensure_ascii=False, indent=1)


def run_bigbar(args):
    """--pillar 模式: 下载 --download 周期主力 K 线(有缓存用缓存), 合并成 --freq,
    可选 --mid N 对信号做中点确认。"""
    base = normalize_freq(args.download)
    freq = normalize_freq(args.freq)
    for f in (base, freq):
        _freq_minutes(f)              # 只做校验: 两者都必须是分钟周期

    pair = bool(args.pillar2)
    tokens = args.pillar2 or args.pillar
    vs = args.vs or ('opposite' if pair else 'all')
    symbols = _expand_pillar(tokens)
    group = '-'.join(str(t).upper() for t in tokens[:6])
    codes = resolve_codes(symbols, args.dominant)
    if not codes:
        raise SystemExit('--pillar 没有给出任何品种')
    end = dt.date.today().strftime('%Y%m%d')
    days = _window_days(args.window, freq)
    if pair:
        days *= 2
    else:
        days += _window_days(args.mid, freq)
    cal_days = int(np.ceil((days + 2) * 1.6)) + 15
    print('[plan] 中点确认: {} 根'.format(args.mid))
    start = (dt.date.today() - dt.timedelta(days=cal_days)).strftime('%Y%m%d')
    print('[plan] 大K线预警  标的 {} 个: {}'.format(len(codes), ' '.join(codes)))
    print('[plan] 下载 {} -> 合并 {}  window={}  recent={}  比较={}  取数 {} -> {}'.format(
        base, freq, args.window, args.recent, vs, start, end))

    sent = {} if args.resend else _load_sent()
    stamp = dt.datetime.now().strftime('%Y-%m-%d')

    def _sent_key(name, start_ts):
        key = '|'.join([name.upper(), start_ts.isoformat(), freq, str(args.window), vs])
        if pair:
            key += '|pillar2'
        return key + '|mid{}'.format(args.mid) if args.mid else key

    found, failed = [], []
    for code in codes:
        try:
            bars = _load_merged(code, base, freq, start, end)
            n = parse_window(args.window, bars)
            recent = _span_bars(args.recent, freq, _bars_per_day(bars))
            # 回看段跨了换月 -> 换成实际主力合约, 它自己的 K 线连续, 价位可比
            if not args.no_adjust and is_continuous(code) and 'dominant_id' in bars.columns:
                needed = 2 * n + 1 if pair else n + recent + 1 + args.mid
                did = bars['dominant_id'].tail(needed).dropna().astype(str)
                if did.nunique() > 1 and did.iloc[-1] != code:
                    try:
                        b2 = _load_merged(did.iloc[-1], base, freq, start, end)
                        if len(b2) >= needed:
                            print('[dominant] {} 回看段内换过主力 -> 改用 {}'.format(code, did.iloc[-1]))
                            code, bars = did.iloc[-1], b2
                            n = parse_window(args.window, bars)
                            recent = _span_bars(args.recent, freq, _bars_per_day(bars))
                    except Exception as e:
                        print('[warn] {} 取数失败({}), 仍用 {}(跨换月的 bar 不参与比较)'.format(
                            did.iloc[-1], e, code))
        except (Exception, SystemExit) as e:
            print('[skip] {} {}'.format(code, e))
            failed.append(code)
            continue
        if len(bars) < n + 1:
            print('[skip] {} 样本不足: {} 根 < {}'.format(code, len(bars), n + 1))
            failed.append(code)
            continue
        hits = find_big_bars(bars, n, recent, vs, pair=pair, mid=args.mid)
        last = bars.index[-1]
        if not hits:
            print('[ok]   {:<8} 无  ({} 根窗口, 最近 {} 根, 最新 {})'.format(code, n, recent, last))
            continue
        # 取最早一根**还没发过**的: --recent 与上次运行有重叠时, 已发过的旧 bar 不能挡住新 bar
        new = []
        for h in hits:
            name = code
            if 'dominant_id' in bars.columns and pd.notna(bars['dominant_id'].iloc[h['i']]):
                name = str(bars['dominant_id'].iloc[h['i']])
            h['name'], h['key'] = name, _sent_key(name, h['start'])
            if h['key'] not in sent:
                new.append(h)
        h = new[0] if new else hits[-1]
        print('[HIT]  {:<8} {} 止 {} 涨跌 {:+g} > 前 {} 根{}最大 {:g}  (最近 {} 根内命中 {} 根{})'.format(
            h['name'], h['time'].strftime('%H:%M %m-%d'), '涨' if h['body'] > 0 else '跌',
            h['body'], n, '反向' if vs == 'opposite' else '', h['ref'], recent, len(hits),
            '' if new else ', 均已发过'))
        if pair:
            print('[HIT]  首次 {:%H:%M %m-%d} 涨跌 {:+g}'.format(h['first_time'], h['first_body']))
        if new:
            found.append(h)

    if failed and len(failed) == len(codes):
        raise SystemExit('没有任何标的取到数据')
    if not found:
        print('[result] 无新预警')
        return 0

    send_email = None
    if not args.no_mail:
        from strength_mail import send_email
    for h in found:
        name, key = h['name'], h['key']
        # 前缀 [大K线] + 末尾标的组, 与强弱榜邮件("SA,NR;SP,UR. ... 化工 ...")区分开
        subject = '[大K线] {}, {}, {}, {} {}'.format(
            name.lower(), h['time'].strftime('%H:%M %m-%d'), freq, args.window, group)
        if pair:
            subject = '[双大K线{}] {}, {:%H:%M %m-%d} / {:%H:%M %m-%d}, {}, {} {}'.format(
                '涨' if h['body'] > 0 else '跌', name.lower(), h['first_time'], h['time'],
                freq, args.window, group)
        if args.mid:
            subject += ' mid{}'.format(args.mid)
        if send_email is None:
            print('[mail] (--no-mail) {}'.format(subject))
            continue
        if send_email(subject, ''):          # 与强弱榜邮件一致: 只用主题, 正文留空
            sent[key] = stamp
    if send_email is not None:
        _save_sent(sent)
    return 0


# ------------------------------------------------------------------ CLI ----

def build_parser():
    p = argparse.ArgumentParser(
        description='期货板块内多空强弱横截面比较',
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('args', nargs='*',
                   help='<品种或合约> ... <start_date> [end_date]')
    p.add_argument('--sector', default=None, help='按板块取标的, 如 有色 / 煤焦钢矿')
    p.add_argument('--list-sectors', action='store_true', help='列出可用板块与品种后退出')
    p.add_argument('--freq', default='30m', help="K 线周期, 如 5/15/30/60 或 '1d' (默认 30m)")
    p.add_argument('--window', default='60',
                   help="回看窗口: 60 = 60 根 bar; 3d = 3 个交易日(按各品种自己的 bar/日折算,"
                        " 夜盘结构不一致时用这个才可比)")
    p.add_argument('--session', choices=['all', 'day'], default='all',
                   help='all = 含夜盘(默认); day = 只用公共日盘时段, 让夜盘结构不同的品种同步')
    p.add_argument('--dominant', default='88', help="裸品种的连续合约后缀: 88 主力 / 99 指数")
    p.add_argument('--dominant-map', action='store_true',
                   help='解析阶段额外调 get_dominant 主力表决定合约。默认不需要: XX88 行情自带 '
                        'dominant_id(bar 级, 更精确)已用于自动换合约。数据缺该列时(如 XX99)才用')
    p.add_argument('--dominant-rule', type=int, default=1,
                   help='get_dominant 的 rule: 1 新规则(默认, 避免换月抖动) / 0 旧规则')
    p.add_argument('--dominant-rank', type=int, default=1,
                   help='get_dominant 的 rank: 1 主力(默认) / 2 次主力')
    p.add_argument('--norm', choices=['rank', 'z'], default='rank',
                   help='横截面归一方式: rank 分位排名(默认, 更稳) / z 标准分')
    p.add_argument('--asof', default=None, help='取哪个时刻的截面(YYYYMMDD 或完整时间), 默认最新')
    p.add_argument('--limit', type=int, default=0, help='板块品种过多时只取前 N 个(0 = 不限)')
    p.add_argument('--vol-lookback', type=int, default=20,
                   help='成交量日内基准的历史天数(默认 20)')
    p.add_argument('--min-liq', type=float, default=0.01,
                   help='剔除末段均量低于板块中位数该比例的僵尸合约(默认 0.01, 0 = 不剔除)')
    p.add_argument('--no-adjust', action='store_true',
                   help='不做换月回补(默认会比例回补价格跳空并排除持仓量台阶)')
    p.add_argument('--no-chart', action='store_true', help='只出表不画图')
    g = p.add_argument_group('大K线预警(给了 --pillar 就进入此模式, 不需要 start_date)')
    modes = g.add_mutually_exclusive_group()
    modes.add_argument('--pillar2', nargs='+', help='两次同向大K线均须在最新 --window 内，默认比较反向涨跌')
    modes.add_argument('--pillar', nargs='+', default=None,
                   help='板块名(化工)或品种列表(ru cu al), 可混写')
    g.add_argument('--download', '--dowload', dest='download', default='5m',
                   help='从米筐下载的周期(默认 %(default)s), 本地合并成 --freq，目标周期须为下载周期的整数倍')
    g.add_argument('--recent', default='3h',
                   help='按信号时间筛选，启用 --mid 时按确认时间: 3h / 90m / 1d / 6(根)')
    g.add_argument('--mid', type=int, default=0, metavar='N',
                   help='最后一次大K线之后连续 N 根最高价均不超过前收与本收的中点，默认 0 关闭')
    g.add_argument('--vs', choices=['all', 'opposite'],
                   help='all = 涨跌(C-前C)大于前 window 内所有 K 线的涨跌(默认); '
                        'opposite = 只需大于其中最大的反向涨跌')
    g.add_argument('--no-mail', action='store_true', help='只打印预警, 不发邮件')
    g.add_argument('--resend', action='store_true', help='忽略已发记录, 命中就发')
    return p


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for i in range(len(argv) - 1):
        if argv[i:i + 2] == ['--vs', '--opposite']:
            argv[i + 1] = 'opposite'
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.mid < 0:
        parser.error('--mid 必须是非负整数')
    if args.list_sectors:
        return _run(args, argv, None)
    tee = _Tee(sys.stdout)
    sys.stdout = tee
    try:
        return _run(args, argv, tee)
    finally:
        sys.stdout = tee.stream


def _run(args, argv, tee):

    if args.list_sectors:
        for sector, syms in sorted(load_sector_map().items()):
            print('{:<8} ({:2d})  {}'.format(sector, len(syms), ' '.join(syms)))
        print('\n注: 板块来自 all_infor.csv 快照, 且只保留"仍有未到期合约"的品种。'
              '\n    快照较旧时某些板块(如股指)会整个消失, 直接把品种写在命令行即可: '
              'python strength.py IF IH IC IM <start> <end>')
        return 0

    if args.pillar or args.pillar2:
        return run_bigbar(args)

    rest = list(args.args)
    dates = [t for t in rest if re.fullmatch(r'\d{8}', t)]
    tokens = [t for t in rest if not re.fullmatch(r'\d{8}', t)]
    if not dates:
        raise SystemExit('缺少 start_date(YYYYMMDD)。用 -h 看用法。')
    start = dates[0]
    end = dates[1] if len(dates) > 1 else dt.date.today().strftime('%Y%m%d')

    if args.sector:
        sectors = load_sector_map()
        if args.sector not in sectors:
            raise SystemExit('未知板块 {}; 可用: {}'.format(
                args.sector, ' '.join(sorted(sectors))))
        tokens = sectors[args.sector] + tokens
        tag = args.sector
    else:
        tag = '-'.join(t.upper() for t in tokens[:6]) or 'universe'

    if not tokens:
        raise SystemExit('至少给一个品种或合约, 或用 --sector 指定板块。')

    freq = normalize_freq(args.freq)
    codes, swap_notes = resolve_universe(
        tokens, args.dominant, start, end, args.window, freq,
        use_map=args.dominant_map and not args.no_adjust,
        rule=args.dominant_rule, rank=args.dominant_rank)
    for note in swap_notes.values():
        print('[dominant] {}'.format(note))
    if args.limit and len(codes) > args.limit:
        print('[info] 标的 {} 个, 按 --limit 只取前 {} 个'.format(len(codes), args.limit))
        codes = codes[:args.limit]
    if len(codes) < 2:
        print('[warn] 只有 1 个标的, 横截面比较没有意义, 仍会输出其绝对指标')

    print('[plan] 标的 {} 个: {}'.format(len(codes), ' '.join(codes)))
    print('[plan] freq={}  window={}  session={}  区间 {} -> {}'.format(
        freq, args.window, args.session, start, end))

    feats, bars, failed, windows = load_panel(
        codes, freq, start, end, args.window, args.vol_lookback,
        adjust=not args.no_adjust, session=args.session)
    if not feats:
        if any(('auth' in m.lower() or 'license' in m.lower()) for _, m in failed):
            raise SystemExit(
                '米筐认证失败: License Key 不存在或未绑定。\n'
                '按本项目约定, 设好环境变量后在同一个窗口重跑即可(不必改代码):\n'
                '    $env:password = "新口令"\n'
                '    python strength.py {} {} {}'.format(
                    ' '.join(tokens[:4]), start, end))
        raise SystemExit('没有任何标的取到数据')

    feats, bars, dropped = filter_illiquid(feats, bars, windows, args.min_liq)
    failed = failed + dropped
    if not feats:
        raise SystemExit('剔除低流动性标的后已无可比标的, 可用 --min-liq 0 关闭该过滤')

    rep, norm, dims, pct = build_report(feats, args.asof, args.norm)
    print_report(rep, tag, freq, args.window, args.norm, failed)

    os.makedirs(OUT_DIR, exist_ok=True)
    csv_path = os.path.join(OUT_DIR, 'strength_{}_{}_{}_{}.csv'.format(tag, freq, start, end))
    rep.to_csv(csv_path, encoding='utf-8-sig')
    print('[data]  已保存 {}'.format(csv_path))
    if tee is not None:
        txt_path = os.path.splitext(csv_path)[0] + '.txt'
        save_text_report(''.join(tee.buf), argv, txt_path)
        print('[text]  已保存 {}'.format(txt_path))

    if not args.no_chart:
        plot_report(rep, dims, tag, freq, start, end, args.window)
        plt.show()
    return 0


if __name__ == '__main__':
    sys.exit(main())



'''
一、命令里各参数的作用
20260901（起始日）

决定"自身历史"从哪天算起，也就是图里灰点的参照范围。
程序会自动再往前多取一段数据，给指标预热用。
改起始日主要是灰点在动，柱子和排名基本不变。
区间最好不短于 1 个月，否则灰点容易贴在两头。
20260915（截止日）

决定比较的是哪个时刻：取所有品种都有数据的最后一根 K 线。
有夜盘的品种会被截到无夜盘品种的收盘，就是输出里的 [align] 那行。
截止日写成未来日期，就等于用到最新数据。化工那张图写的 12-15，实际比较时刻是今天 12-03 15:00。
--freq 30m（K 线周期）

所有指标都按这个周期计算。
周期越短越灵敏，噪声也越大。
每天的 K 线根数、成交量的日内对比基准、判断"动量/均值回复"的阈值，都跟着它变。
--window 3d（回看窗口）

只看最近 3 个交易日，按每个品种自己每天的 K 线根数换算。
30 分钟线下，有夜盘的品种约 48 根，无夜盘的约 24 根。
它定义了"强"指多长时间：柱子回答的是"过去 3 个交易日谁最强"。
如果写纯数字（如 60），就是固定 60 根，夜盘结构不同的品种覆盖的时间长短就不一样了。
二、图怎么读
左图柱子 = 强弱分（-100 到 +100）

表示板块内的相对强弱：各项指标在板块里排名后加权合成。
红色是强于板块中位，绿色是弱于中位，柱端数字就是强弱分。
因为是排名，板块普涨时也一定有一半是绿的。绿只说明"相对落后"，不代表在跌。
左图灰点 = 绝对分位

表示当前状态在这个品种自己历史里排在什么位置。
换算后画在同一根横轴上：灰点在 0 右边，说明强于自身历史中位；在 +80 附近，说明处于自身历史前 10%。
柱子和灰点结合起来看：

情况	含义
柱红、点在右	真强，适合做多
柱绿、点在右	普涨中的落后者，不适合做空
柱红、点在左	弱势板块里的抗跌者
柱绿、点在左	真弱，适合做空
右图方格 = 五个维度的板块内得分（-1 到 1，红强绿弱）

五个维度：幅度（涨跌多少）、趋势质量（走得顺不顺）、微观结构（K 线收在高位还是低位）、订单流（主动买卖和成交均价位置）、持仓量（增仓方向）。
用来看强弱分是被什么推起来的。几个维度同时偏红（同向共振）更可信。
方格是各项等权平均，强弱分是加权合成，所以两者不会完全对上。
三、化工这张图的解读（截面 12-03 15:00）
板块整体偏强。 大部分灰点都在 0 右边，多数品种处在自己 11 月以来的中高位。程序给的状态也是"动量占优"，适合顺着强弱分用。
真强：PL、PP、L、MA。 柱子和灰点都在右侧。但 PL 和 PP 的持仓量维度略绿，说明上涨时增仓不多，可能有空头回补的成分，追多要小心。
真弱：UR、SH、SP2703。 柱子和灰点都在左侧，其中 UR 最弱（-83，灰点约 -79）。所以程序建议的"多 PL / 空 UR"正好符合"真强配真弱"。
BR、EB、PX、TA、BU 是普涨中的落后者，不该当空头腿。 它们柱子是绿的，但灰点仍在右侧，本身其实还在涨。
BZ、SA 的绝对强度被低估了。 强弱分只有 31 到 33，但灰点在 +70 以上，自身处在高位，只是这 3 天在板块里排中游。
NR、RU 主要靠资金推动。 持仓量维度是全板块最红的（0.93、0.75）。
OP 值得留意。 幅度和趋势是绿的，但微观结构、订单流、持仓量是红的。也就是价格还没动，盘口和资金已经先转强，可能是转强前兆。
新资金确认：SP2703、UR。 这两个品种近期新开仓比例最高，而且都处在弱势，可以理解为弱势里有新资金主动进场。具体是加空还是抄底，要看持仓量那一栏的方向。
'''

# rqdata — 期货行情分析工具集

基于米筐 rqdatac 的期货行情分析脚本集合。项目里有**三个相互独立的功能模块**，外加一组数据辅助工具，
共用同一套行情下载与缓存（`spread.py`）和同一套米筐口令配置。

## 模块总览

先找到自己要做的事，再看对应章节：

| 我想… | 用哪个 | 章节 |
| --- | --- | --- |
| 看两个合约的跨期价差（曲线 / K 线） | `spread.py` | [一、价差分析](#一价差分析) |
| 看任意多条腿、任意系数的组合价差（跨品种、蝶式） | `co_spread.py` | [一、价差分析](#一价差分析) |
| 看某品种"下月 vs 下月+N"连续滚动的跨期价差 | `cmp.py` | [一、价差分析](#一价差分析) |
| 比较一个板块内各品种谁强谁弱 | `strength.py` | [二、板块强弱](#二板块强弱) |
| 检验强弱分对未来有没有预测力 | `ic.py` | [二、板块强弱](#二板块强弱) |
| 定时跑强弱榜，把最强/最弱两个发邮件 | `strength_mail.py` | [二、板块强弱](#二板块强弱) |
| 最近出现比前几天所有 K 线都大的 K 线时发邮件预警 | `strength.py --pillar` | [2.1 大K线预警](#大k线预警---pillar) |
| 按均线、MACD、DIFF 或 KDJ 条件发邮件 | `kline_mail.py` | [K 线条件提醒](#k-线条件提醒) |
| 查看本地缓存的行情数据 | `peek.py` | [三、数据工具](#三数据工具) |
| 批量下载行情、取主力合约、导出合约信息 | `*.ipynb` | [三、数据工具](#三数据工具) |

文件依赖关系（箭头表示"导入/读取"）：

```
                    ┌── co_spread.py   组合价差
spread.py ◄─────────┼── cmp.py         连续跨期价差
                    ├── kline_mail.py  K 线条件提醒（调用 strength_mail.py 发信）
(下载 + 缓存 +      ├── peek.py        查看缓存
 绘图 + 口令)       └── strength.py ◄── ic.py   板块强弱 / 预测力检验
                          ▲
                          └── strength_mail.py   定时发邮件
                          │
                          └── all_infor.csv   (合约信息快照, 由 downloaddata1.ipynb 导出)
```

### 目录说明

| 目录 / 文件 | 内容 | 是否提交 |
| --- | --- | --- |
| `spread_data/` | 米筐行情缓存 `<合约>_<周期>.pickle`，所有 .py 脚本共用 | 否（`.gitignore`，早期少量已提交） |
| `charts/` | 各脚本输出的图表 PNG，文件名前缀标明来源（见下） | 按需 |
| `cmp_data/` | `cmp.py` 输出的价差明细 CSV | 已有的保留 |
| `strength_data/` | `strength.py` 输出的横截面明细 CSV | 否（结果文件） |
| `kline_sent.json`、`kline_mail.log` | K 线提醒的发送记录和日志 | 否（本地运行文件） |
| `all_infor.csv` | 全市场期货合约信息快照，`strength.py` 用它取板块与品种 | **是（输入文件）** |
| `10min/` | notebook 下载的分钟线 CSV，供 `process.py` 使用 | 是 |

`charts/` 文件名前缀：`spread_` / `kline_` ← `spread.py`；`cospread_` / `cokline_`（`_value` / `_ratio`）← `co_spread.py`；
`cmp_` ← `cmp.py`；`strength_` ← `strength.py`。

口令文件：`.env`（本地口令，**不提交**）/ `.env.example`（模板，提交），见 [四、口令配置](#四口令配置米筐-license--邮箱)。

### 通用约定

- **日期**一律 `YYYYMMDD`；`end_date` 省略时取今天。
- **周期**：纯数字表示分钟（`5` / `30` / `120`），带单位直接用（`15m` / `1d` / `1w`）。
- **合约代码**大小写均可：具体合约 `ru2609`；主力连续 `RU88`；指数 `RU99`。
- **缓存**：先读 `spread_data/`，覆盖不到请求区间才联网下载；米筐登录失败时会降级使用已有缓存。
  当天分钟线在同一连续交易时段内尚未到下一根结束时间时复用缓存；午休、日盘收盘后已有该时段末根时也直接复用。到夜盘开始时重新检查，日线和周线仍按原规则刷新。
- 首次使用前先在 `.env` 中配置米筐口令，见 [四、口令配置](#四口令配置米筐-license--邮箱)。

---

## 一、价差分析

### 1.1 `spread.py` — 两合约跨期价差

价差 = 近月 − 远月。不给周期时画"两腿收盘曲线 + 价差曲线"；给了周期时画"两腿 K 线 + 价差 K 线"三栏图。

```powershell
python spread.py ru2606 ru2609 20260401 20260505              # 日线曲线图
python spread.py sp2611 sp2701 20260701 20260905 5            # 5 分钟 K 线
python spread.py sp2611 sp2701 20260701 20260905 30 --precise # 用 1 分钟数据修正价差影线
```

| 参数 | 说明 |
| --- | --- |
| `<leg1> <leg2>` | 两个合约 |
| `<start> [end] [period]` | 区间与周期 |
| `--chart auto\|line\|candle` | 强制曲线或 K 线 |
| `--precise` | 价差 K 线的高低点默认是两腿极值的包络（偏大），加此项用 1 分钟数据算真实极值 |

### 1.2 `co_spread.py` — 多腿组合价差

腿写在最前面，`<系数> <合约>` 成对给出（也支持 `2*y2701`，或裸写 `y2701` 表示系数 1）。
不写正负号时**第一条腿为 +、其余为 −**；显式写号则以显式为准，可做三腿及以上组合：

```powershell
python co_spread.py 2 y2701 1 p2701 20260701 20260905 30 --precise   # 2*豆油 - 1*棕榈油
python co_spread.py +1 y2701 +1 p2701 -2 oi2701 20260701 20260905 1d # 三腿
```

图分 N+1 栏：每条腿各自的 K 线 + 组合价差 K 线，共用同一条 x 轴。

**跨品种必看**：各腿单位、合约乘数不同，直接加减报价没有经济含义，用 `--mode` 切换价差口径：

| `--mode` | 计算 | 适用 |
| --- | --- | --- |
| `price` | Σ 系数 × 价格 | 同品种跨期、单位相同的品种 |
| `value`（默认） | Σ 手数 × 价格 × 合约乘数，减去期初值 = 固定手数持仓的真实盈亏（元） | 看实际赚亏；`--neutral` 按期初名义金额中性自动配手数，`--mult SC=1000,BU=10` 覆盖乘数 |
| `ratio` | ln(P1) − Σ β·ln(Pi)，画均值 ±1σ/±2σ，打印 z 值、半衰期、ADF t 值 | 统计套利/均值回归；`--beta auto`（默认 OLS 估计，含后视偏差）或 `--beta coef` |

```powershell
python co_spread.py 1 sc2701 1 bu2701 20260701 20260905 1d --mode value --neutral
python co_spread.py sc2701 bu2701 20260701 20260905 1d --mode ratio
```

### 1.3 `cmp.py` — 连续滚动跨期价差

对区间内每个交易日，取所在月 M，计算"下月合约 − 下月+gap 月合约"的收盘价差，拼成一条连续曲线，
用于观察某品种跨期结构的季节性和长期水平。

```powershell
python cmp.py ru 20260101 20260630 1    # 1 月的交易日 -> RU2602 - RU2603
python cmp.py ru 20260101 20260630 2    # 1 月的交易日 -> RU2602 - RU2604
```

输出：图表到 `charts/cmp_*.png`，明细到 `cmp_data/cmp_*.csv`。

---

## 二、板块强弱

两个脚本配套使用：先用 `strength.py` 看**当下**谁强谁弱，再用 `ic.py` 验证这个强弱分**历史上**有没有预测力、该顺着做还是反着做。

### 2.1 `strength.py` — 板块内多空强弱横截面

只用每根 K 线的六个字段 `open/high/low/close/volume/open_interest`（有 `total_turnover`
时额外用于 VWAP 与流动性），算出七个维度的无量纲指标，再在**同一时刻**做横截面排名：

| 维度 | 代表指标 |
| --- | --- |
| A 幅度 | `z_disp` 位移 / (σ·√n)，相对随机游走的标准差倍数；`atr_disp` 以 ATR 为单位的位移 |
| B 趋势质量 | `er` Kaufman 效率比、`reg_t`/`r2` 回归斜率 t 值、`di_diff` 归一化 DMI、`vr` 方差比、`trendiness` |
| C 微观结构 | `clv` 收盘位置、`body_eff` 实体效率、`shadow_asym` 影线不对称、`mfe_mae_edge` 推进质量 |
| D 订单流 | `bvc` BVC 主动买卖失衡、`cmf` 资金流、`vwap_dev`/`above_vwap` VWAP 控盘度 |
| E 持仓量 | `oir` = \|ΔOI\|/V 开平强度、`oi_signed` 净开仓方向、`quadrant` 价仓四象限、`oi_turn` 持仓周转 |
| F 流动性 | `vol_z`（已去日内 U 型季节性）、`amihud` 冲击成本 |
| G 波动 | `atr_pct`、`semivar_ratio` 下行/上行半方差比 |

```powershell
python strength.py --list-sectors                                           # 看有哪些板块
python strength.py --sector 有色 20260901 20260915 --freq 30m --window 3d   # 板块内排名
python strength.py --sector 农产品 20260901 20260915 --freq 30m --window 3d --session day
python strength.py ru cu al zn ni 20260901 20260915 --freq 30m              # 自选品种
```

裸品种字母会被解析成主力连续合约（`ru` → `RU88`，可用 `--dominant 99` 改成指数合约）；
带数字的按具体合约原样使用。常用开关：`--window` 回看窗口、`--session all|day` 时段、
`--norm rank|z` 横截面归一方式、`--asof` 指定截面时刻、`--min-liq` 剔除临近交割的僵尸合约。

#### 夜盘结构不一致（务必注意）

板块内夜盘结构混合是常态：农产品 7 个品种只有 CS 有夜盘，有色的 LC/PS/SI 无夜盘，
贵金属 AG/AU 交易到 02:30 而 PD/PT 无夜盘。**`--window` 按 bar 数给时，不同品种覆盖的
物理时长不同，横截面就不可比**——实测 BU 有夜盘 345 bar/日、EC 无夜盘 225 bar/日，
同样的 `--window 60` 覆盖时长相差 53%，足以让排名完全反转：

| 窗口设置 | 第 1 名 | 最后 1 名 |
| --- | --- | --- |
| `--window 60`（BU 0.2 日 / EC 0.3 日） | EC2612 (+58.6) | BU2701 (−32.6) |
| `--window 3d`（两者均 3.0 交易日） | BU2701 (+80.3) | EC2612 (−50.0) |

两个办法（脚本检测到结构不一致时会主动警告）：

- **`--window 3d`**（推荐）按各品种自己的 bar/日折算，保留夜盘，覆盖同样多的交易日
- **`--session day`** 只用公共日盘时段，所有品种落在同一个时钟上，代价是丢掉夜盘信息

#### 主力连续合约的换月

`XX88` 是拼接序列，换月时新旧主力的**成交量和持仓量属于两个不同的合约，根本接不上**——
价格还能靠回补接，量仓不能。所以按两层处理：

**第一层（首选）：换成实际主力合约。** 米筐的 `XX88` 行情自带 **`dominant_id`** 列，标明
每根 bar 属于哪个实际合约，**bar 级精确**。若窗口内 `dominant_id` 不唯一（跨了换月），就把
标的从 `RB88` 换成截面时刻的实际主力合约 `RB2701`——它换月前也一直在交易，有自己完全连续
的 OHLCV+OI，从源头上没有拼接问题。

```powershell
python strength.py rb hc i 20260801 20260902 --freq 30m --window 3d
# [dominant] RB88 窗口内换过主力 -> 改用 RB2701
#            注意: 该合约成为主力前成交量/持仓基数低, vol_z 与 oir 会偏高...
```

**代价**：该合约成为主力之前成交量基数很低，所以 `vol_z`/`oir` 会系统性偏高
（实测换月当口 `RB2701` 的 `vol_z=1.172` vs 同板块 `HC88` 的 `0.229`）。这是主力切换的
机械效应，不是资金涌入，读表时要打折。

`--dominant-map` 可在解析阶段额外调
`rqdatac.futures.get_dominant(underlying_symbol=..., rule=1, rank=1)` 查每日主力表
（`rule=1` 是新规则，避免主力反复抖动切换），在数据缺 `dominant_id` 时有用（如 `XX99`
指数合约）；主力表缓存在 `spread_data/dominant_*.pickle`。`--no-adjust` 关闭全部换月处理。

**第二层（退路）：仍用 `XX88` 时做回补。**

- **价格按比例回补**（ratio adjustment）使序列连续。把跳空那根置 NaN 再 ffill 是无效的，
  实测那只会把跳空推迟一根（`r[200]` 归零，但 `r[201]` 原样承接了 +6.6%）。
- **持仓量在换月点置 NaN 排除**。换月时 ΔOI 是"旧主力→新主力"的台阶而非真实增减仓，
  实测可达真实值的 594 倍，会让 `oi_signed` 冲到 +1.001（理论上限 1.0）、`quadrant`
  把换月读成"价涨仓增 = 最强多头"，**刚换月的品种因此被判成全板块最强**。
  注意不能置 0——0 会被四象限读成"减仓"，同样是假信号。
- 换月点识别同样优先用 `dominant_id`。启发式（价格跳变 **且** 持仓量台阶）只在没有该列时
  兜底，且**并不可靠**：实测 RB 在 2026-08-31 21:30 的真实换月，价格只跳 1.36%（未超
  `8×σ`）、`|ΔOI|/OI` 只有 0.33（未超阈值），启发式一处都没检出；而取并集放宽后，又会在
  具体合约上把 33 处正常隔夜跳空误判成换月。
- 只对 `XX88`/`XX99` 生效。具体合约（`BU2609`）没有换月概念，不做任何回补——它的价格
  跳空是真实的隔夜跳空，持仓量剧变是真实的增减仓，都是有信息的，不能当噪声抹掉。

两个读表要点：

- **强弱分**是板块内的**相对**排名（−100~+100），**绝对分位**是各标的在自身历史中的位置。
  两者背离时（板块内最强但绝对分位很低）说明整个板块在跌，只是它跌得少。
- 输出末尾的 `VR` 方差比是**状态开关**而非强弱：`VR` 高→动量占优，强弱分顺着用；
  `VR` 低→均值回复占优，更适合做「多最强/空最弱」的反向配对。分钟级 `VR` 会被买卖价差
  跳动系统性压低，所以分钟线的判读阈值用 0.80/1.00，日线以上才用 0.95/1.05。

#### 大K线预警 `--pillar`

给了 `--pillar` 就进入预警模式，不需要 start_date：

```powershell
python strength.py --pillar 化工 --freq 30m --window 3d --recent 1d
python strength.py --pillar ru cu al zn ni --freq 30m --window 3d --recent 1d --download 10m --no-mail
```

- `--pillar` 和 `--pillar2` 默认下载 5 分钟主力 K 线，复用 `spread_data/` 缓存，本地按时钟合并成 `--freq` 指定的周期（默认 30 分钟）。
  第二条命令用 `--download 10m` 改为下载 10 分钟线。目标周期须为下载周期的整数倍。
- 旧版省略 `--download` 时，下载周期跟随 `--freq`。已有计划任务若写了 `--download 10m`，仍会下载 10 分钟线，删去该参数即可使用新的默认值。普通强弱榜仍按 `--freq` 下载。
- 大K线的涨跌幅度 `|本根收盘价 − 前一根收盘价|` 须超过之前 `--window` 内的最大值（示例为 3 个交易日）。
  `--vs opposite` 只和反向涨跌比较。
- 两种模式默认都不检查中点。加 `--mid N` 后，信号之后连续 N 根 K 线的最高价都须
  小于或等于 `(信号收盘价 + 前一根收盘价) / 2`。例如 `--mid 2` 等后两根收完再判断。
  `--recent` 此时按第 N 根后续线的结束时间筛选，邮件仍标注信号时间。不同 N 独立去重。
- `--recent` 可写 `3h` / `90m`（按交易时长）、`1d`（一个交易日的根数）或纯数字（根数）。
  定时运行时应覆盖两次运行之间的全部 K 线（含夜盘），用 `1d` 最省心。
- 每个品种只发最早一根还没发过的；已发记录在 `strength_data/bigbar_sent.json`，`--resend` 忽略记录。
  窗口重叠、没有新行情时都不会重复发。
- 回看段跨了换月时改用实际主力合约；`--no-mail` 只打印不发信。

#### 两次同向大K线预警 `--pillar2`

```bash
python strength.py --pillar2 化工 --freq 30m --window 3d --recent 1d --download 10m --vs opposite --no-mail
```

两次上涨或两次下跌均可，中间允许间隔。每次的收盘价变化绝对值都要严格超过各自前
`--window` 内的最大反向涨跌幅度（沿用原规则，无反向时按 0 比较）。
从最新一根 K 线往前数，**两次都须出现在最近 `--window` 内**，有多次时取最近一次配对。
例如窗口为 36 根时，第一根最早可为倒数第 36 根。`--recent` 和 `--mid` 均不延长这个窗口。
`--recent` 默认按第二次出现时间筛选，
加 `--mid N` 时仅对第二次做中点确认。默认使用 `--vs opposite`，兼容 `--vs --opposite`。
去掉 `--no-mail` 即可发信，按第二次信号独立去重。


### 2.2 `ic.py` — 强弱分预测力检验

回答"今天算出的强弱分，对未来到底有没有预测力"。对每个历史截面算强弱分，与未来 h 根 K 线的收益做比较。
参数与 `strength.py` 基本一致。

```powershell
python ic.py --sector 有色 20260401 20260920 --freq 30m --window 3d
python ic.py cu al zn ni pb sn 20260401 20260920 --freq 1d --window 5
python ic.py --sector 焦煤钢矿 20260101 20260920 --freq 30m --window 3d --horizons 1,4,8,16
```

| 输出指标 | 含义 | 怎么读 |
| --- | --- | --- |
| Rank IC | 强弱分排名与未来收益排名的 Spearman 相关 | >0 强者恒强（顺做）；<0 反转（反做）；≈0 无预测力 |
| IC_IR | IC 均值 / IC 标准差 | \|IC_IR\| < 0.3 基本不值得交易 |
| t 值 | IC 均值的 t 统计量 | \|t\| < 2 可能只是噪声 |
| TopBot | 做多前 1/3、做空后 1/3 的等权组合收益 | 已对冲板块整体方向 |

| 专有参数 | 说明 |
| --- | --- |
| `--horizons 1,4,8` | 未来多少根 K 线，默认按周期自动给 |
| `--lag 1` | 信号出来后隔几根才建仓；默认 1 防前视，设 0 会让 IC 虚高 |
| `--step` / `--frac` | 每隔几根取一个截面 / 多空各取多少比例 |

结果只打印在终端，不写文件。

### 定时发邮件 `strength_mail.py`

依次运行文件开头 `COMMANDS` 里的 strength.py 命令（直接粘贴命令行，一行一条），每条发一封邮件，主题形如：

```
AO,LC;NI,SN. 2026-12-04 15:10 有色 20260901 f 30m w 3d
```

`;` 前是最强两个，后是最弱两个，都按从强到弱排列。邮件只有主题、正文为空，明细见 `strength_data/` 下的 csv/txt 报告。命令失败时发一封以"[失败]"开头的通知邮件，运行日志写在 `strength_mail.log`。

```powershell
python strength_mail.py                       # 跑 COMMANDS 里的全部命令
python strength_mail.py "python strength.py --sector 有色 20260901 --freq 30m --window 3d"
```

#### Windows 计划任务

程序填 `cmd.exe`，参数填 `/c "D:\tools\rcdata\run_p_sectors_StrenghtWeak.bat"`，起始目录填项目目录。大 K 线任务换用下表中的另一个文件名。按本机安装位置调整路径。

| 任务 | BAT 入口 | 启动日志 |
|---|---|---|
| 强弱榜 strength_mail | `run_p_sectors_StrenghtWeak.bat` | `strength_mail_task.log` |
| 大 K 线 strength_alert | `run_p_bigkxianMid2_doublebigk.bat` | `strength_alert_task.log` |

两个 BAT 都指定使用 ntfy.sh。在本机 `.env` 填写手机订阅的 `NTFY_TOPIC`，需要认证时填写 `NTFY_TOKEN`。可通过环境变量 `RC_PYTHON` 指定 Python 解释器路径。

在项目目录运行以下自检，检查依赖导入和大 K 线命令参数。自检不取行情、不发通知，结果写入各自的启动日志。

```powershell
.\run_p_sectors_StrenghtWeak.bat --check
.\run_p_bigkxianMid2_doublebigk.bat --check
```

排查时先按时间查看启动日志中的 Python 路径、错误输出和 `END exit_code`，再查业务日志 `strength_mail.log`。任务历史显示完成时仍需检查返回码。若返回 `9009` 且命令被截断，检查 BAT 是否保留 CRLF 换行。若命令完整，检查解释器路径。

大K线预警（`--pillar`）由 strength.py 自己判断、有命中才发信。强弱榜与预警拆成两个计划任务：

| 任务 | 时间（工作日） | 参数 | 说明 |
| --- | --- | --- | --- |
| `strength_mail` | 12:00、20:45 | `strength_mail.py` | 跑 `COMMANDS` 里的强弱榜命令 |
| `strength_alert` | 08:30、12:00、20:45 | `strength_mail.py "<预警命令1>" "<预警命令2>"` | 只跑预警，08:30 提前查出夜盘大 K 线 |

预警命令只写在 `strength_alert` 的 BAT 里，不要同时放进 `COMMANDS`：两个任务同一时刻运行时，
都会读到"还没发过"，同一根 K 线会各发一封。

强弱榜不放在 08:30：板块里有无夜盘品种，截面会对齐到前一天 15:00，结果与前一晚 20:45 的完全相同。
非交易日两个任务都会自动跳过。

---

## K 线条件提醒

在本项目目录运行 `kline_mail.py`。默认检查一次，显示各条规则的命中情况，预览尚未发送的提醒。只有加上 `--send` 才会发邮件。

```powershell
python kline_mail.py
python kline_mail.py --offline                 # 只读本地行情和交易日历
python kline_mail.py --rule "period=1h ma10<ma20N diff<0 macd<0"
python kline_mail.py --send                    # 检查一次，命中时发送
python kline_mail.py --loop 60 --send          # 每 60 秒检查一次
```

### 设置品种和规则

在脚本顶部修改 `SYMBOLS` 和 `RULES`。品种可用主力连续代码（如 `EB88`）或指定合约（如 `MA2703`）。`RULES` 中每条规则后面跟一条附言，无附言填 `""`。命令行可重复指定 `--rule`，本次运行只检查指定的规则。

周期支持 30 分钟的整数倍（小于一天，如 `30m`、`1h`、`2h`）、日线 `1d` 和周线 `1w`。各条规则独立检查，同一条里的条件必须全部满足。`N` 不区分大小写，位置决定它作用于哪个条件。

| 示例 | 触发时机 |
| --- | --- |
| `period=30m ma5>ma20 macd>0` | 每根收盘时同时满足两个条件的 30 分钟 K 线都可触发 |
| `period=30m ma5>ma20N macd>0` | MA5 刚上穿 MA20，且当前 MACD 柱为正 |
| `period=30mN ma5>ma20 macd>0` | 上一根未同时满足两个条件，当前首次同时满足 |

均线之间、KDJ 的 K/D/J 之间可用 `>` 或 `<` 比较。`diff` 是快慢 EMA 之差，`macd` 是柱值，两者均与 0 比较。

### 行情、发信和迁移

- 脚本使用本项目的 `spread.py`、`strength_mail.py` 和 `.env`，无需保留 `rcdata_str` 目录。所有周期由 `spread_data/<合约>_30m.pickle` 聚合，交易日历为 `spread_data/trading_dates.csv`。缺少最新应收盘的行情时跳过该合约，避免用旧信号发信。
- 发信前按[四、口令配置](#四口令配置米筐-license--邮箱)设置 `SMTP_USER` 和 `SMTP_TOKEN`。先核对脚本中的 `KLINE_MAIL_TO`，多个地址用英文逗号分隔，留空才使用 `.env` 中的 `MAIL_TO`。
- 发送成功后，脚本在项目根目录的 `kline_sent.json` 记录已提醒的合约、周期、条件和 K 线时间。预览不会更新记录。
- 从旧项目迁移 Windows 计划任务时，将“起始于”改为本项目目录，参数可填 `kline_mail.py --send`。若参数中有旧脚本的绝对路径，也要一并更新。避免新旧任务同时运行导致重复发信。

---

## 三、数据工具

| 文件 | 用途 | 用法 |
| --- | --- | --- |
| `peek.py` | 查看 `spread_data/` 里的缓存：概览、某天数据、交易时段结构（有无夜盘、每日 bar 数） | `python peek.py --list`<br>`python peek.py PK88 5m --day 20260918`<br>notebook 中 `from peek import peek; df = peek('PK88_5m')` |
| `downloaddata1.ipynb` | 导出 `all_infor.csv`（全市场合约信息）；按合约批量下载分钟线到 `10min/` | 在 VS Code / Jupyter 中逐格运行 |
| `downloaddata.ipynb` | 批量下载指数（`XX99`）/ 主力连续（`XX88`）行情；生成主力切换表 | 同上，下载路径写在格子里，按需修改 |
| `i2505_5min_kline.ipynb` | 示例：取单合约（I2505）指定时刻前 N 个交易日的 5 分钟 K 线并画图 | 同上 |
| `process.py` | 列出 `10min/` 下的合约 CSV，按到期排序并给出每个合约"到期前 3 个月 / 前 1 个月"的日期 | `python process.py` |

> 想更新 `strength.py` 用的板块/品种列表时，重跑 `downloaddata1.ipynb` 中导出 `all_infor.csv` 的格子。

---

## 四、口令配置（米筐 license / 邮箱）

口令**一律不写进代码和 notebook**，放在项目根目录的 `.env` 文件里。`.env` 已在 `.gitignore` 中，不会被提交；仓库里只提交模板 `.env.example`。

首次使用（或换一台机器）：

```powershell
copy .env.example .env      # 然后编辑 .env 填入真实值
```

```ini
password=米筐 license
SMTP_USER=发件邮箱
SMTP_TOKEN=邮箱 SMTP 授权码
MAIL_TO=收件邮箱1,收件邮箱2
```

读取由 `envconf.py` 完成：`spread.py`（所有 .py 脚本都经由它取口令）、`strength_mail.py` 和各 notebook 都 `from envconf import require`。它按文件位置找 `.env`，所以从任何工作目录运行、或作为 Windows 计划任务运行都能读到。

- **已存在的同名环境变量优先于 `.env`**：临时换口令可以在当前 PowerShell 窗口里 `$env:password = "新口令"`，再在同一个窗口里运行脚本。
- 缺少某项配置时，脚本会提示该在 `.env` 里加哪一行。
- notebook 修改 `.env` 后重启 kernel 即可生效。
- 环境变量名为小写 `password`，Windows 下大小写不敏感。

### 通知方式配置

`strength.py`、`strength_mail.py` 和 `kline_mail.py` 共用 `strength_mail.py` 的统一通知入口。复制 `.env.example` 为 `.env` 后，在其中选择实际发送方式：

```ini
# email 或 ntfy，默认是 email
NOTIFY_BACKEND=ntfy

# 手机 ntfy App 订阅 https://ntfy.sh/<NTFY_TOPIC>
NTFY_SERVER=https://ntfy.sh
NTFY_TOPIC=你的随机长主题名
NTFY_TOKEN=
NTFY_PRIORITY=high
```

`NOTIFY_BACKEND=email` 时沿用原来的 SMTP 配置。`NOTIFY_BACKEND=ntfy` 时不读取 SMTP 配置，通知通过 ntfy HTTP API 发送。`kline_mail.py` 的 `KLINE_MAIL_TO` 仅在邮箱方式下生效。

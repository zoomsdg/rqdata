# rqdata — 期货跨期价差分析工具

基于米筐 rqdatac 的期货跨期价差查看/对比工具。

| 文件 | 用途 |
| --- | --- |
| `spread.py` | 两个合约的跨期价差（曲线图 / 价差 K 线图），数据缓存在 `spread_data/` |
| `co_spread.py` | 任意条腿 + 任意系数的**组合价差**（跨品种/蝶式等），复用 `spread.py` 的下载与缓存 |
| `cmp.py` | 连续跨期价差（近月 vs 远月）滚动曲线，复用 `spread.py` 的缓存 |
| `strength.py` | **板块内多空强弱横截面比较**：由 OHLCV+持仓量算多维指标并排名，输出到 `strength_data/` 与 `charts/` |
| `downloaddata.ipynb` / `downloaddata1.ipynb` | 批量下载合约行情 |
| `i2505_5min_kline.ipynb` | 单合约 5 分钟 K 线示例 |

用法见各文件顶部的 docstring，例如：

```powershell
python spread.py ru2606 ru2609 20260401 20260505
python co_spread.py 2 y2701 1 p2701 20260701 20260905 30 --precise   # 2*豆油 - 1*棕榈油
python cmp.py ru 20260101 20260630 1
```

`co_spread.py` 的腿写在最前面，`<系数> <合约>` 成对给出（也支持 `2*y2701` 或裸写 `y2701` 表示系数 1）。
不写正负号时**第一条腿为 +、其余为 −**；显式写号则以显式为准，可做三腿及以上组合：

```powershell
python co_spread.py +1 y2701 +1 p2701 -2 oi2701 20260701 20260905 1d
```

跨品种时各腿单位、合约乘数不同，直接加减报价没有经济含义，用 `--mode` 切换价差口径：

| `--mode` | 计算 | 适用 |
| --- | --- | --- |
| `price`（默认） | Σ 系数 × 价格 | 同品种跨期、单位相同的品种 |
| `value` | Σ 手数 × 价格 × 合约乘数，减去期初值 = 固定手数持仓的真实盈亏（元） | 看实际赚亏；`--neutral` 按期初名义金额中性自动配手数，`--mult SC=1000,BU=10` 覆盖乘数 |
| `ratio` | ln(P1) − Σ β·ln(Pi)，画均值 ±1σ/±2σ，打印 z 值、半衰期、ADF t 值 | 统计套利/均值回归；`--beta auto`（默认 OLS 估计，含后视偏差）或 `--beta coef` |

```powershell
python co_spread.py 1 sc2701 1 bu2701 20260701 20260905 1d --mode value --neutral
python co_spread.py sc2701 bu2701 20260701 20260905 1d --mode ratio
```

## 板块强弱横截面（`strength.py`）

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

### 夜盘结构不一致（务必注意）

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

### 主力连续合约的换月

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

图分 N+1 栏：每条腿各自的 K 线 + 组合价差 K 线，共用同一条 x 轴，输出到 `charts/`。

## 米筐口令配置（环境变量覆盖）

所有需要口令的文件都遵循同一规则：**文件里先写死一个默认口令，若环境变量 `password` 存在则用它覆盖**。

```python
RQ_PASS = "<文件内的默认口令>"
RQ_PASS = os.environ.get('password') or RQ_PASS
```

涉及 `spread.py`（`cmp.py` 由它导入）、`downloaddata.ipynb`、`downloaddata1.ipynb`、`i2505_5min_kline.ipynb`。
换口令时设环境变量即可，不必改代码；不设时按文件内默认值运行。
环境变量名为小写 `password`，Windows 下大小写不敏感。

### .py 脚本

在当前 PowerShell 窗口里设置，然后在**同一个窗口**运行脚本：

```powershell
$env:password = "新口令"
python spread.py ru2606 ru2609 20260401 20260505
```

### .ipynb notebook

`$env:password` 只作用于当前 PowerShell 会话，而 notebook 的 kernel 继承的是**启动它的那个进程**的环境变量，所以不能在已经开着的 VS Code / Jupyter 里指望它生效。三选一：

1. **`.env` 文件（VS Code 里最省事）** — 在项目根目录建 `.env`，重启 kernel 即可生效（VS Code Jupyter 扩展会把它注入 kernel 环境）。`.env` 已在 `.gitignore` 中，不会被提交：

   ```ini
   password=新口令
   ```

2. **从设好变量的 PowerShell 启动** — 变量会被子进程继承：

   ```powershell
   $env:password = "新口令"
   code .          # 或 jupyter lab
   ```

3. **永久写入用户环境变量** — 设置一次，之后**重启 VS Code**（仅重启 kernel 不够，VS Code 主进程的环境是启动时快照的）：

   ```powershell
   [Environment]::SetEnvironmentVariable('password', '新口令', 'User')
   ```

验证是否生效，在 notebook 里跑：

```python
import os; print(os.environ.get('password'))
```

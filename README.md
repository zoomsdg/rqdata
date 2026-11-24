# rqdata — 期货跨期价差分析工具

基于米筐 rqdatac 的期货跨期价差查看/对比工具。

| 文件 | 用途 |
| --- | --- |
| `spread.py` | 两个合约的跨期价差（曲线图 / 价差 K 线图），数据缓存在 `spread_data/` |
| `co_spread.py` | 任意条腿 + 任意系数的**组合价差**（跨品种/蝶式等），复用 `spread.py` 的下载与缓存 |
| `cmp.py` | 连续跨期价差（近月 vs 远月）滚动曲线，复用 `spread.py` 的缓存 |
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

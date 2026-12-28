# Lumo Trade

<div align="center">
  <p><strong>本地优先的 A 股智能投研工作站</strong></p>
  <p>行情 · 资金 · 量化 · 风控 · 模拟盘 · 复盘</p>

  <p>
    <a href="https://github.com/Lumonote/lumo-trade/actions/workflows/build.yml"><img src="https://github.com/Lumonote/lumo-trade/actions/workflows/build.yml/badge.svg" alt="Build status"></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MITNC--1.0-blue" alt="License: MITNC-1.0"></a>
    <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+"></a>
    <a href="https://v2.tauri.app/"><img src="https://img.shields.io/badge/Tauri-2-FFC131?logo=tauri&logoColor=black" alt="Tauri 2"></a>
    <a href="https://www.sqlite.org/"><img src="https://img.shields.io/badge/SQLite-local--first-003B57?logo=sqlite&logoColor=white" alt="SQLite"></a>
  </p>
</div>

<p align="center">
  <img src="docs/images/lumo-trade-luozi-wuhui.png" alt="落子无悔：Lumo Trade 的人生之路与未来之美" width="100%">
</p>

> **落子无悔。** Lumo Trade 把“观察市场 → 发现机会 → 研究个股 → 识别风险 → 模拟执行 → 跟踪复盘”串成一条可追溯的本地投研链路。

Lumo Trade 面向 A 股研究、量化实验和投资复盘场景。它不是自动荐股工具：评分、规则、回测和 AI 解读都保留数据依据与风险提示，最终判断由使用者完成。

## AI 软件定制 · 智能体开发 · 业务自动化

让 AI 接入你的业务流程，减少重复操作，提升工作效率。

- **AI 软件定制**：Web 应用、桌面工具、企业知识库、智能数据分析。
- **智能体开发**：客服助手、办公助手、多步骤任务执行与业务系统集成。
- **业务自动化**：数据采集与整理、文档处理、报表生成、跨系统流程自动执行。

从需求梳理到开发交付，围绕你的实际场景设计与落地。

**欢迎带着具体需求来聊。扫码添加微信，备注「AI 定制」。**

<p align="center">
  <img src="assets/wechat_ai_services_qr.jpg" width="260" alt="微信联系二维码 · AI 软件定制、智能体开发与业务自动化">
</p>

## 为什么使用 Lumo Trade

- **研究链路完整**：从市场全景、候选池、分层评分到个股深研、风险决策和复盘沉淀，减少在多个工具之间切换。
- **本地优先**：自选、任务、报告、模拟台账和 SQLite 数据仓库默认留在本机；外部数据源按配置调用。
- **解释优先**：30 个量化模型、技术指标、资金与情绪因子，以及可解释规则引擎共同构成评分依据。
- **风险同屏**：机会分与市场、板块、个股、持仓四层风险一起查看，避免只看信号不看风险。
- **可选 Kronos 预测**：集成 Kronos 金融 K 线基础模型，支持 CPU、CUDA 和 Apple MPS；预测结果用于研究，不替代规则与风控。

## v2.2.0 更新（2026-12-18）

- **分周期选股**可对比 1、3、5、10 日观察榜和原榜，跟踪验证结果，并结合大盘风险复核入场条件。
- **投资组合**支持自定义策略和权重，回放全市场历史信号，查看扣费后胜率、沪深 300 基准、超额收益、回撤与交易明细。
- **模拟盘自动跟单**支持机会榜、投资组合与选股条件，可检查撮合及跟踪到期委托。
- **业务数据智能体**可跟随当前页面或手动选择查询范围，结合股票、日期和页签给出摘要及数据来源。后台支持自定义模型供应商和连通测试。
- **应用更新**在设置页展示当前版本、GitHub 正式版更新记录和适配本机的安装包。安装包版本随发布标签生成。

## v2.1.9 更新（2026-12-05）

- **大盘体检**：新增七维市场压力、跨市场研判、金融衍生品、广度与估值、量价日历、涨跌停研究及指标关系网络；板块深度支持持续资金、相对强度、成分扩散和轮动路径，融资风险与“谁买谁卖”保留各自的数据日期和覆盖范围。
- **宏观与股市关系**：集中查看增长物价、货币信用、海外环境和财政执行，研究政策事件、库存周期及指数联动。“A股企业回报与资金成本”对照五个指数的盈利收益率与中国十年期国债收益率，展示利差、历史分位和可确认的穿越事件；点位参考线不作为目标价。
- **短线大屏**：独立全屏查看板块与个股异动、涨跌停、人气攀升、大笔买卖及市场快讯，支持关联穿透、筛选、历史归档和 CSV 导出，各来源独立更新并保留真实时点。
- **条件选股**：高级条件可折叠，提供 24 种形态标签及底部埋伏三档；新增 N字反转、倍量过左峰、均线粘合、箱体突破、老鸭头、强势趋势，结果保留命中依据并复用本地日线缓存。
- **股票日记**：用月历记录观察与决策，输入 `@` 关联股票并留存行情、板块、大盘和技术指标快照；支持本地草稿、按文字/股票/板块组合检索、追加复盘与 Markdown 导出，正式保存后保留原文和当时快照。
- **评分、回测与桌面打包**：修正评分权重接入、模型身份和价格/金额口径，补齐可审计输入与候选验证；修复桌面冻结环境评分归零、失败结果混入推荐及回测、收盘日期切换和历史查询问题，macOS 安装镜像改用 `hdiutil` 生成。

完整变更见 [CHANGELOG](CHANGELOG.md)，升级与数据保留说明见[升级指南](packaging/UPGRADE.md)。

## 核心能力

| 模块 | 能力 |
| --- | --- |
| 市场全景 | 指数行情、全市场热力图、板块动量、实时资讯与系统健康度 |
| 大盘体检 | 七维压力、跨市场与衍生品研判、板块深度、融资风险、参与者资金、广度估值、量价历史与涨跌停研究 |
| 宏观研究 | 宏观简报、政策事件、库存周期、股市关系、股债利差及盈利收益率与资金成本对照 |
| 短线大屏 | 板块/个股异动、大单监控、封板与人气榜、市场快讯及关联明细 |
| 机会挖掘 | 热榜、热门板块、资金流向、超跌反弹、低位放量等候选源；多因子评分与报告生成 |
| 个股工作台 | 行情、资金、筹码、基本面、概率推演、操盘风控、量化矩阵、AI 解读等分析页签 |
| 条件选股 | 行情、资金、盘口、吸筹、龙虎榜、机会分、量化模型与牛股挖掘组合筛选；24 种技术形态及命中依据 |
| 风险与机遇 | 机会 × 风险矩阵、市场/板块/个股/持仓风险分层和组合观察 |
| 操作计划 | 自选/挖掘机会/模拟持仓共用大盘、板块、趋势与仓位门控；条件式试仓、确认加仓、锁定止损与分档退出 |
| 资金与期指 | 主力净流入、龙虎榜、量化行为、IF/IH/IC/IM 行情、基差和席位趋势 |
| 形态搜股 | 手绘或载入形态，检索相似股票并查看曲线对比与历史后验表现 |
| 模拟盘与复盘 | 本地账户、模拟成交、持仓跟踪、报告库、机会历史和自动复盘 |
| 股票日记 | 月历写作、股票关联与冻结行情快照、组合检索、追加复盘及 Markdown 导出 |

### 新版功能入口

启动 Web UI 后，以下路径均相对于本地服务地址（默认 `http://localhost:7070`）；桌面端可从侧栏或顶部按钮进入。

| 功能 | 页面路径 | 使用说明 |
| --- | --- | --- |
| 大盘体检 | `/desktop/market_health` | [数据时点、更新与指标口径](docs/market_health.md) |
| 板块深度 | `/desktop/market_health?section=sectors` | [资金持续性与成分穿透](docs/market_health.md#板块深度) |
| 宏观经济 | `/desktop/market_health?section=macro` | [盈利收益率与资金成本模型](docs/market_return_cost_research.md) |
| 条件选股 | `/desktop/screener` | [六项新增形态定义](docs/screener_patterns.md) |
| 短线大屏 | `/desktop/short_term`，或右上角“短线大屏” | [自动监控、来源与历史查询](docs/short_term_screen.md) |
| 股票日记 | `/desktop/stock_journal` | [写作、快照与复盘边界](docs/stock_journal_design.md) |

大盘研究首次打开可使用随附历史基线，页面保留实际截止日；完整更新或各分区更新在后台执行，来源失败时继续显示原数据及日期。历史查询不会用今天的记录补成过去。股票日记的归属日与快照捕获时间分别保存，选择过去日期补记不会重建当时行情。

## 界面截图与功能说明

以下截图来自本地 Web UI / Tauri 桌面端，用于展示信息组织方式和典型研究流程。截图中的行情、日期、股票和新闻均为采集时的示例数据，实际内容取决于数据源、交易日和本地配置。

### 市场总览与实时信息

| 界面 | 说明 |
| --- | --- |
| <img src="docs/images/screenshots/02-overview.png" alt="总览页面" width="640"> | **总览**：集中查看指数方向、监控股票、最新机会、板块热点和系统状态；顶部搜索可直接进入个股工作台。 |
| <img src="docs/images/screenshots/03-market-heatmap.png" alt="大盘云图" width="640"> | **大盘云图**：用矩形面积表示成交额、颜色表示涨跌，支持按行业下钻到板块和个股，并查看指定交易日。 |
| <img src="docs/images/screenshots/01-realtime-hotspots.png" alt="实时热点" width="640"> | **实时热点**：按热点股票、热点板块、异动和新闻源筛选信息流；不同来源用标签区分，便于快速定位事件线索。 |

### 机会发现与研究

| 界面 | 说明 |
| --- | --- |
| <img src="docs/images/screenshots/04-discovery-engine.png" alt="机会挖掘引擎" width="640"> | **挖掘引擎**：把候选获取、全局预载、并发评分、漏斗筛选、LLM 深度分析、报告生成和结果入库拆成可观察阶段，并显示并行任务进度。 |
| <img src="docs/images/screenshots/06-opportunity-data.png" alt="机会数据" width="640"> | **机会数据**：按最新结果、股票池、板块池、历史分析和形态回测浏览机会；支持搜索、查看评分依据和打开个股分析。 |
| <img src="docs/images/screenshots/07-pattern-search.png" alt="形态搜股" width="640"> | **形态搜股**：手绘或载入一段形态，在本地指纹库中检索相似股票，并查看相似度、误差和后续表现。 |
| <img src="docs/images/screenshots/14-capital-dragon.png" alt="个股工作台" width="640"> | **个股工作台**：汇总资金面、技术面、筹码机构、模型预测和回测等信号；各指标保留来源和状态，便于复核。 |
| <img src="docs/images/screenshots/15-panel-jury.png" alt="多空评审团" width="640"> | **多空评审团**：按宏观、价值、成长、技术、中国价投、游资和量化等流派分组展示规则化观点，分别给出评分、依据和多空倾向，用于交叉验证而非生成单一结论。 |

### 资金、期指与量化行为

| 界面 | 说明 |
| --- | --- |
| <img src="docs/images/screenshots/11-capital-main-force.png" alt="主力资金榜" width="640"> | **主力资金榜**：按单日或区间查看主力净流入、机构和大单拆分，支持勾选多只股票后批量发起分析。 |
| <img src="docs/images/screenshots/12-quant-activity.png" alt="龙虎榜" width="640"> | **龙虎榜**：查看上榜原因、机构买卖、龙虎榜净买入和成交占比，并展开股票详情。 |
| <img src="docs/images/screenshots/13-stock-review.png" alt="量化活跃度" width="640"> | **量化交易分析**：展示拉升、杀跌、炸板、疑似砸盘等行为统计，以及量化活跃板块和收割预警，作为风险线索使用。 |
| <img src="docs/images/screenshots/05-index-futures.png" alt="股指期货" width="640"> | **股指期货**：覆盖 IF、IH、IC、IM 的合约行情、现货、基差和中金所前 20 席位多空持仓，支持按交易日查询。 |

### 产业图谱、模拟盘与配置

| 界面 | 说明 |
| --- | --- |
| <img src="docs/images/screenshots/08-star-orbit.png" alt="星轨图谱" width="640"> | **星轨图谱**：以产业链为中心组织概念板块和个股，支持轨道、板块和概念视图切换，以及钉选股票继续深研。 |
| <img src="docs/images/screenshots/10-paper-orders.png" alt="模拟盘委托" width="640"> | **模拟盘**：记录模拟委托、成交和撤单状态，验证仓位、持有周期和策略执行；不会触发真实交易。 |
| <img src="docs/images/screenshots/09-settings.png" alt="后台配置" width="640"> | **后台配置**：管理 LLM Provider、接口地址、模型、数据源、模拟盘参数和 SQLite 备份恢复；密钥只保存在本地配置目录。 |

### 使用建议

建议先从“总览”确认市场与数据源状态，再进入“机会挖掘”或“资金榜单”形成候选池，随后在“个股工作台”复核因子和风险，最后用“模拟盘”和“报告库”沉淀结果。截图中的信号是研究线索，不代表买卖指令。

机会挖掘完成后，可在工作台的「分周期选股」切换 1、3、5、10 个交易日，分别查看原榜与候选的扣费胜率、平均净收益、最差一成及发布后的名单跟踪。打开「验证口径与数据覆盖」查看每期样本量和保留原榜的原因。新扫描的快照支持按名单顺序复核入场条件。[分周期选股与验证口径](docs/opportunity_horizons.md)说明了起算价格、调参方式和风险限制。

自选股和挖掘机会直接展示近期K线、结构触发区与失效线；个股工作台的“市场周期”“操盘风控”展示完整价格图、三类操作模型的确认条件与模拟账户额度。规则结合道氏高低点、温斯坦阶段、波动收缩、威科夫测试和唐奇安突破的技术思想，保留分型的实际确认日期，盘中信号等待收盘。周线不足时明确标注日线代理，分型不冒充完整缠论，成长资料不足不宣称完整CAN SLIM。板块面板同时展示持续相对强度、广度、资金状态和已验证拐点；板块走势由成分股聚合收益绘制，不合成虚假K线。入场仍需通过大盘、板块、盈亏比、报价与仓位门控；锁定止损不会自动下移，每页候选共享额度，跨页执行前须重新核算。默认阈值与目标情景不代表回测胜率。

实现范围：本版是行情结构候选，不是完整SEPA系统；[原著目录](https://www.mheducation.com/highered/mhp/product/trade-like-stock-market-wizard-how-achieve-super-performance-stocks-any-market.html)还涵盖基本面、业绩质量、催化因素和风险管理。1.3倍量能、0.75收缩比等是本应用的研究阈值，尚未完成独立样本外收益验证。交互图复用[Plotly配置接口](https://plotly.com/javascript/configuration-options/)，无图表库时保留OHLC矢量图。

“锁定计划”将价位快照保存在用户目录 `config/trading_plans.json`，刷新只更新条件状态，不下移原止损。7个自然日后需要复核并重新制定；已持仓时重新制定也不能放宽止损。锁定不会产生交易委托，每档止盈需人工记录执行进度。

## 架构

```text
Tauri 2 桌面壳
    │
    ├── 原生 JavaScript + Jinja2 + Plotly 前端
    ├── Robyn 本地 API（webui/）
    ├── 规则引擎 + 量化模型 + 可选 Kronos 推理
    └── SQLite 本地数据层（data_store/）
             │
             └── TuShare / AKShare / 东方财富 / 新浪等数据源
```

桌面端通过 `src-tauri/` 启动本地 Robyn 服务；源码运行与 CI 打包均使用 `webui/run_robyn.py`。打包工作流默认使用 `lite` 后端，以缩短构建时间；需要模型推理时请按源码方式安装完整依赖。

## 快速开始

### 1. 下载安装包（推荐）

前往 [GitHub Releases](https://github.com/Lumonote/lumo-trade/releases) 下载对应平台的安装包：

| 平台 | 安装包 | 说明 |
| --- | --- | --- |
| macOS · Apple Silicon | `*.dmg`（arm64） | M 系列芯片 |
| macOS · Intel | `*.dmg`（x64） | Intel 芯片；Apple Silicon 也可经 Rosetta 运行 |
| Windows | `*.msi` / `*.exe` | x64 |

安装包已内置本地后端，**不需要**单独安装 Python、Node.js 或 Rust，装完双击即用。

升级前请彻底退出应用，再覆盖安装。自选股独立保存在用户目录下的 `config/watchlist.json`（macOS：`~/Library/Application Support/com.lumo.trade/`；Windows：`%APPDATA%\com.lumo.trade\`），不随安装包替换。旧版目录中的清单会在新目录尚无清单时自动迁移；保存时同步生成 `watchlist.json.bak`，文件异常时从备份恢复并保留损坏文件。已有清单（包括主动删空的清单）不会被安装包或旧目录覆盖。

> 推送 `v*` / `V*` 标签才会生成 GitHub Release，约定使用小写 `v`（如 `v2.1.9`）；平时推送到 `main` / 其他分支的产物只留在
> Actions 的 Artifacts 中，保留期分别为 14 天 / 7 天。

#### macOS：安装后第一次打不开怎么办

社区构建没有购买 Apple 开发者证书，安装包使用 **ad-hoc 签名**（等同于未签名），也没有送给 Apple 做
公证（notarization）。所以 macOS 的 Gatekeeper **必然会拦一次**，你看到的多半是下面几种提示之一：

- 「"Lumo Trade" 无法打开，因为 Apple 无法检查其是否包含恶意软件。」
- 「"Lumo Trade" 无法打开，因为无法验证开发者。」
- 「"Lumo Trade" 已损坏，无法打开。你应该将它移到废纸篓。」

这三种提示说的是同一件事：**系统无法验证开发者身份**，而不是安装包真的损坏或下载失败。按下面的顺序
处理，第 1 步不行再往下走：

1. **拖入「应用程序」**：打开 dmg，把 `Lumo Trade.app` 拖进「应用程序」。
2. **右键打开**：在「应用程序」里 **按住 Control 点击（或右键）** App → 选「打开」→ 在弹窗里再点一次
   「打开」。注意：直接双击只会出现「移到废纸篓 / 完成」，不会给你「打开」按钮。
3. **在系统设置里放行**：「系统设置 → 隐私与安全性」，滚到底部「安全性」区域，会看到被拦截的提示，
   点「仍要打开」并输入登录密码确认。（macOS 15 起弹窗不再提供「打开」，只能走这里。）
4. **移除隔离属性**（提示「已损坏」或前几步都无效时最有效）：

   ```bash
   xattr -dr com.apple.quarantine "/Applications/Lumo Trade.app"
   open "/Applications/Lumo Trade.app"
   ```

   若直接从 dmg 挂载卷里运行，把路径换成挂载卷下的 App，例如
   `xattr -dr com.apple.quarantine "/Volumes/Lumo Trade/Lumo Trade.app"`。
5. **仍然打不开**：先确认安装包与芯片架构匹配（Apple Silicon 用 arm64 包，Intel 用 x64 包），或改用
   下面的「从源码运行」。

几点补充说明：

- **只从本仓库 Releases 下载。** 第三方转发的包无法核对来源，也不要为了省掉一次弹窗就全局关闭 Gatekeeper。
- 放行只需要做一次，之后系统会记住这个选择。
- 想彻底消除弹窗，需要 Apple Developer Program 会员（99 美元/年）做 Developer ID 签名 + 公证；社区构建
  不做这件事，属于预期行为，不是本项目可以「修好」的缺陷。

#### Windows：SmartScreen 提示

Windows 安装包同样未做代码签名，SmartScreen 会提示「Windows 已保护你的电脑」。点「更多信息」→「仍要运行」
即可继续安装。

#### 卸载与本地数据

应用数据（SQLite 数据库、报告、日志、配置）不在 `.app` 内部，卸载应用后仍然保留：

| 平台 | 数据目录 |
| --- | --- |
| macOS | `~/Library/Application Support/com.lumo.trade/` |
| Windows | `%APPDATA%\com.lumo.trade\` |

需要彻底清理时，先把应用拖入废纸篓，再删除上面的目录（**删除前请先备份**，整库快照可在「后台配置 → 数据与模拟盘」里导出）。

### 2. 从源码运行

#### 环境要求

- Python 3.11 或更高版本（CI 与打包均使用 3.11）
- Node.js 22（仅开发或构建桌面端需要）
- Rust stable 与 Tauri 系统依赖（仅开发或构建桌面端需要）
- 可选：CUDA 或 Apple MPS；可选：Playwright Chromium（爬虫与浏览器采集）

> **Intel macOS / Python 3.13 的 torch 说明**：torch 自 2.3 起不再发布 Intel macOS wheel。`requirements.txt`
> 已按平台分流，Intel Mac 会退回可用的 2.2.x，Intel Mac + Python 3.13 则自动跳过 torch。打包默认的 `lite`
> 模式本就不含 torch / modelscope —— 数据、机会挖掘和 Web 界面照常可用，只有 Kronos 模型推理类功能不可用。

#### 安装依赖

建议使用虚拟环境：

```bash
python3.11 -m venv .venv
source .venv/bin/activate                 # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

如需浏览器采集：

```bash
pip install playwright
playwright install chromium
```

### 3. 配置数据源（TuShare 需要一定积分）

```bash
python scripts/setup_tushare.py
python scripts/check_environment.py
```

**关于 TuShare 积分**：TuShare Pro 的接口按「积分」分级开放，一个 Token 并不等于所有数据都能取。本项目
用到的数据里，**有一部分需要 5000 积分**才能调用（例如筹码/成本分布、机构调研等），资金流向、龙虎榜、
股东户数、财务三大表等多为 2000 积分档，基础日线行情门槛最低。积分不够时程序不会崩，对应页面会明确显示
「数据不可用 / 已降级 / 仍使用历史数据」。

还没有账号的话，可以通过邀请链接注册（通过邀请注册可累积积分，更快到达 5000 积分门槛）：

> **TuShare 邀请注册**：<https://tushare.pro/weborder/#/login?reg=711997>

注册后在用户中心复制 Token，填入「后台配置 → TuShare 数据源」，或直接运行 `python scripts/setup_tushare.py`
按提示交互写入。Token 与 LLM API Key 只写本地配置目录，**不要提交到 Git**：

| 运行方式 | Token 落盘位置 |
| --- | --- |
| 源码运行 | `config/tushare_config.json` |
| macOS 安装包 | `~/Library/Application Support/com.lumo.trade/config/tushare_config.json` |
| Windows 安装包 | `%APPDATA%\com.lumo.trade\config\tushare_config.json` |

不配置 Token 也能跑：AKShare / 东方财富 / 新浪等公开数据源配合本地缓存兜底，但覆盖面和稳定性会下降，
报告里会标注实际使用的来源。具体数据源与模型配置见 [桌面端完整指南](docs/Lumo_Trade_桌面端完整指南.md)。

### 4. 启动 Web UI

```bash
cd webui
python run_robyn.py
```

打开 <http://localhost:7070>。也可以使用兼容入口 `python run.py`；两者都会启动 Robyn 服务。

### 5. 开发与打包桌面端（可选）

```bash
npm ci
npm run desktop:dev      # 开发模式（tauri dev）
npm run desktop:build    # 本机构建安装包（tauri build）
```

本地要打出可用的安装包，需要**先构建内置后端**，Tauri 再把它作为 resource 打进包里（顺序不能反）：

```bash
python packaging/scripts/build_backend.py --clean --mode lite
npm run desktop:build
```

跨平台构建由 [.github/workflows/build.yml](.github/workflows/build.yml) 负责：推送到任意分支产出测试包，
推送到 `main` 产出正式包，只有推送 `v*` / `V*` 标签才会把安装包附到 GitHub Release。构建矩阵为
macOS（arm64 + x64，`macos-latest` / `macos-15-intel`）与 Windows；Linux 因构建失败已临时下线。
各平台构建先等待离线市场回归通过；macOS 先生成 `.app`，再由 `packaging/scripts/build_macos_dmg.sh` 制作 `.dmg`。

## 常用目录

```text
analysis/       评分规则、量化分析与评审团
data_store/     SQLite 仓储与多源数据适配
docs/           功能、架构、部署和回测文档
model/          Kronos 模型与预测接口
scripts/        数据采集、配置、检查和研究脚本
webui/          Robyn API、模板、静态资源与服务
src-tauri/      Tauri 2 桌面壳
tests/          Python 测试
```

## 测试与质量检查

运行完整 Python 测试：

```bash
python -m pytest tests/ -q
```

运行与 CI 一致的市场离线验收（前端语法、指定单测和浏览器交互）：

```bash
python -m playwright install --only-shell chromium  # 首次安装匹配的浏览器
python scripts/check_market_regressions.py
```

该入口使用临时配置与 SQLite，不需要启动 Web UI 或采集线上行情；可传 `--suite unit` 或 `--suite browser` 分组运行。

涉及评分规则、数据源或模拟盘的改动，请同时补充对应测试，并在 Pull Request 中说明数据假设、回测区间和验证结果。

## 文档

- [文档导航索引](docs/00_文档导航索引.md)
- [Lumo Trade 桌面端完整指南](docs/Lumo_Trade_桌面端完整指南.md)
- [系统架构技术文档](docs/03_系统架构技术文档.md)
- [投资机会挖掘系统文档](docs/01_投资机会挖掘系统完整文档.md)
- [因子打分体系与回测优化](docs/04_因子打分体系与回测优化完整技术文档.md)
- [大盘体检、宏观研究与数据口径](docs/market_health.md)
- [盈利收益率与资金成本模型研究](docs/market_return_cost_research.md)
- [指标关系网络](docs/market_correlation_network.md) · [涨跌停区间研究](docs/market_limits.md)
- [条件选股新增技术形态](docs/screener_patterns.md)
- [短线大屏](docs/short_term_screen.md) · [股票日记](docs/stock_journal_design.md)
- [评分接入与验证边界](docs/scoring_activation_audit.md) · [桌面评分归零修复](docs/scoring_frozen_regression_20261129.md)
- [Web UI 使用说明](webui/README.md)
- [更新日志](CHANGELOG.md) — 版本历史与变更记录
- [贡献指南](CONTRIBUTING.md) · [行为准则](CODE_OF_CONDUCT.md) · [安全策略](SECURITY.md)

## 贡献

欢迎提交 Issue、改进文档和 Pull Request。提交前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)，保持改动聚焦，并在 PR 中提供复现步骤和验证结果。

## 友链

欢迎在 [LINUX DO](https://linux.do/) 社区交流 Lumo Trade 的使用经验。

## 捐赠一点 token

Lumo Trade 是靠 token 喂大的——每一次个股深研、每一轮多空辩论，背后都是实打实的模型推理开销。

如果它帮到了你，欢迎**捐赠一点 token**：所有打赏都会用来补贴模型推理与数据源的调用成本，让它能继续跑下去。

完全自愿，不构成任何服务对价，不影响功能与授权，也不构成任何投资建议。

<p align="center">
  <img src="assets/wechat_appreciation_qr.jpg" width="300" alt="微信赞赏码 · 捐赠一点 token">
</p>

## 许可

Lumo Trade 中由 Lumonote 持有版权的部分采用 [MIT + NO CLAUDE License（MITNC-1.0）](LICENSE)，属于源码可见许可。该许可不向 Anthropic 及第 2(a) 条列明的相关主体授权。独立用户为自身目的使用工具的条件见第 2(c) 条。再分发时须保留版权声明、许可声明和第 2 条限制。

来自 [Kronos](https://github.com/shiyu-coder/Kronos) 的原始代码沿用 [ShiYu 的 MIT 许可](LICENSE-Kronos)，模型论文见 [arXiv:2508.02739](https://arxiv.org/abs/2508.02739)。[Three.js](webui/static/vendor/three-r180/LICENSE) 等第三方组件保留各自的许可。

## 免责声明

Lumo Trade 用于数据分析、策略研究和模拟复盘，不提供持牌证券投资咨询服务。行情、资金、评分、回测、形态相似度、主力/控盘代理指标和 AI 解读不代表未来收益，也不构成投资建议。真实交易前请独立核验数据、流动性、滑点、交易成本和适当性风险。

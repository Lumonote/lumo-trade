# Kronos Web UI

Lumo Trade 的本地投研界面，涵盖大盘研究、机会发现、个股分析、模拟盘与股票日记，并保留可选的 Kronos 模型预测控制台。

当前开发版本为 `v2.2.0`（2026-12-10）；完整变更见 [CHANGELOG](../CHANGELOG.md)，安装与打包说明见 [根目录 README](../README.md)。

## ✨ Features

- **Stock analysis home page**: Unified dashboard for opportunity discovery, batch analysis, module health and reports
- **Pattern search canvas (形态搜股)**: Top-bar button opens a full-screen modal — draw any close-price shape or pick a stock code to find the top-30 A-share stocks whose 30-day normalized close curves match best. Backed by a SQLite fingerprint cache (`data/pattern_fingerprints.db`).
- **Investment opportunity discovery**: Launches the existing multi-source opportunity mining flow from the browser
- **Batch stock analysis**: Runs the existing batch collector/scorer against a custom stock pool
- **Clickable stock K-line view**: Click any opportunity stock to load its K-line chart from local data or Eastmoney
- **Quant model panel**: Shows current opportunity-discovery model triggers and model heat distribution
- **Report center**: Opens generated opportunity, batch, single-stock and major-positive-news reports
- **Real market overview**: Displays provider-backed index quotes when available; unavailable quotes are shown explicitly
- **LLM business-data assistant**: After enabling a model with an API key, a draggable floating assistant pet appears on desktop menu pages and the short-term screen. It defaults to all connected datasets; when placed over a supported sidebar menu, it prioritizes that menu's read-only query skills, then returns to global mode when moved away. Answers include source, actual data date, coverage and limitations. Journal text, futures details, paper-trading ledgers and report bodies are not connected yet.
- **大盘体检与宏观研究**：七维压力、跨市场及金融衍生品、板块深度、融资风险、参与者资金、广度估值、涨跌停、指标关系网络与宏观股市联动；保留观测时点与缺失状态。
- **盈利收益率与资金成本**：在宏观经济页比较五个指数的盈利收益率与中国十年期国债收益率，展示利差、历史分位和确认穿越；参考线用于描述比较关系，不生成目标价。
- **条件选股**：组合筛选、底部埋伏三档、24 种形态标签、实际命中依据及本地日线缓存。
- **投资组合**支持自定义选股条件、持有期和资金权重，可以按组合筛选全市场，查看历史胜率和逐笔交易。
- **短线大屏**：全屏板块/个股异动、大笔买卖、涨跌停、人气攀升和市场快讯，支持穿透、检索和 CSV 导出。
- **股票日记**：月历写作、`@` 股票、冻结行情快照、本地草稿、文字/股票/板块组合检索、追加复盘和 Markdown 导出。
- **Multi-format data support**: Supports CSV, Feather and other financial data formats
- **Smart time window**: Fixed 400+120 data point time window slider selection
- **Real model prediction**: Integrated real Kronos model, supports multiple model sizes
- **Prediction quality control**: Adjustable temperature, nucleus sampling, sample count and other parameters
- **Multi-device support**: Supports CPU, CUDA, MPS and other computing devices
- **Comparison analysis**: Detailed comparison between prediction results and actual data
- **K-line chart display**: Professional financial K-line chart display

## 🚀 Quick Start

> 后端**只有 Robyn 一条链路**（`webui/robyn_app.py`）。早期文档里的 `webui/app.py`（Flask）**已不存在**，
> `python app.py` 会直接报文件不存在。安装、macOS 安全提示处理、TuShare 积分与 Token 配置见
> [根目录 README](../README.md#快速开始)。

### Method 1: Start with Python script（推荐）

```bash
cd webui
python run_robyn.py      # 显式 Robyn 入口
```

### Method 2: Start with the compatible entry

```bash
cd webui
python run.py            # 与 run_robyn.py 等价，会先做依赖自检
```

### Method 3: Start with Shell script

```bash
cd webui
chmod +x start.sh
./start.sh
```

After successful startup, visit http://localhost:7070

默认监听 `0.0.0.0:7070`，可用环境变量覆盖：`KRONOS_HOST`、`KRONOS_PORT`（端口被占用时报错的提示里也会带到这两个变量）。

## 📍 Web Routes

- `http://localhost:7070/`: comprehensive stock analysis home page
- `http://localhost:7070/desktop/features`: Tauri desktop full feature overview
- `http://localhost:7070/prediction`: original Kronos K-line prediction console
- `http://localhost:7070/particles`: real-time market particle visualization

v2.1.9 新增与扩展页面（更改端口时使用对应服务地址）：

| 页面 | 路径 |
| --- | --- |
| 大盘体检 | `/desktop/market_health` |
| 板块深度 | `/desktop/market_health?section=sectors` |
| 融资风险 / 谁买谁卖 | `/desktop/market_health?section=financing` / `?section=participants` |
| 宏观经济 / 广度与估值 | `/desktop/market_health?section=macro` / `?section=breadth` |
| 条件选股 | `/desktop/screener` |
| 投资组合 | `/desktop/portfolio` |
| 短线大屏 | `/desktop/short_term`，也可使用右上角“短线大屏”按钮 |
| 股票日记 | `/desktop/stock_journal` |

## 大模型供应商配置

后台默认展示一个 DeepSeek 分析模型，并提供连通测试。需要时可以添加自定义供应商，同一时间只启用一个模型。

当前支持 OpenAI Chat Completions、OpenAI Responses、Anthropic Messages、Gemini Interactions/generateContent 和阿里云 DashScope 原生协议。供应商与模型都可编辑；保存前可用“测试连接”检查接口和模型。API Key 保存在本机用户配置中，界面只显示掩码；重命名供应商会迁移已有 Key，删除供应商会一并清除关联 Key。旧配置中的 api_style: openai/dashscope 会自动映射到对应协议。

桌面设置页还会查询 GitHub 正式 Release，使用 `v主.次.修订` 标签判断是否有更新，并显示发布说明及当前系统/架构可用的安装包。发布版本标签与桌面安装包版本分别展示；下载后运行安装包升级，本地用户配置和数据目录会继续复用。

## 业务数据智能体

在“后台配置”启用一个已配置 API Key 的 LLM 模型后，桌面菜单页和短线大屏会显示可拖动的悬浮桌宠。默认范围为全部已接入数据集；把桌宠停在侧栏菜单、短线大屏面板/详情，或个股工作台/K线弹窗上时，会优先当前区域，移到其他位置则恢复全局模式。个股区域自动带入股票代码与当前分析模块；短线详情会带入选中股票、板块和日期。问答面板显示当前范围并高亮命中区域，桌宠位置会在本机浏览器会话间保留。区域范围由服务端白名单限制，只读查询会在回答下列出实际数据日期、来源、覆盖和限制。

短线大屏自己的盘口异动、涨跌停、人气、板块关系、矩阵和新闻内容尚未接入查询工具；当前停在这些区域时可查数据来源状态，选中个股详情后可查该股票已接入的本地日K、估值、财报与事实。个股工作台和K线弹窗只开放选中股票的已接入研究数据。

接口为 `POST /api/agent/query`，请求体示例：

```json
{
  "question": "最近一个交易日的指数和市场宽度如何？",
  "scope": "page",
  "page": "market_health",
  "area": "",
  "filters": {"section": "breadth"},
  "history": []
}
```

`scope` 可取 `page` 或 `all`。`page` 只允许当前页面及可选区域映射的查询技能；`all` 允许全部六类已接入技能。`area` 是前端已登记的面板标识，服务端会验证上下文中的代码和日期，并按区域收窄工具白名单。最近对话和只读查询结果会发送给当前启用的 LLM 用于规划与总结；API Key 不会写入提示词。股票日记正文、期指合约明细、模拟盘台账和报告正文目前不在该接口范围内。

## 🖥️ Desktop Shell

The desktop package now uses Tauri as the native shell and reuses the Robyn Web UI as a local backend.

```bash
npm ci
npm run desktop:dev
npm run desktop:build
```

The Tauri entry opens `/desktop/features`, which keeps the stock-analysis workflow on one complete page.
The sidebar pages remain as focused shortcuts for overview, opportunities, workbench, pattern search, settings, and reports.
大盘体检、条件选股和股票日记也有独立侧栏入口。开发分支为 `v2.2.0`，桌面 bundle 版本独立维护，当前为 `1.1.7`。

## 📋 Usage Steps

### Stock Analysis Home

1. Open `/` to review the latest opportunity report, market snapshot, module health and generated artifacts.
2. Click a stock in **投资机会** to switch the K-line chart and per-stock quant model panel.
3. Use **机会挖掘** to start the existing `scripts/run_opportunity_discovery.py` flow in a background job.
4. Use **批量分析** to start the existing `analysis.batch_processor` flow for a custom stock pool.
5. Track background progress in **任务队列** and open output files from **报告库** or **批量结果**.
6. 使用顶部 **形态搜股** 按钮打开 Modal，「手绘形态」画一条曲线或「选股票形态」输入代码 → 点击检索 → 右侧列出近 30 日形态最相似的 Top-30 股票；点击列表项可在下方查看曲线对比图。首次使用需点击 Modal 顶部「刷新指纹库」（约 10-15 分钟），之后每日 16:30 后台自动刷新。

### 大盘体检与宏观研究

1. 打开“大盘体检”，先核对各指标的实际行情日、披露日、覆盖范围及缺失状态；随附历史基线可供首次查看，不代表当天行情。
2. 使用完整更新或分区更新启动后台任务。板块深度查看持续资金与成分分布；融资风险、谁买谁卖分别查询所选日期或区间，并保留各自的数据时点。
3. 在“宏观经济”选择研究指数、因子和窗口后应用查询；简报、政策事件、库存周期和股市联动保留各自口径。“A股企业回报与资金成本”默认沪深300，可切换五个指数及 1/3/5 年或全部历史视图。
4. 在“广度与估值”查看参与度、趋势广度和估值分布，并通过每日数据查询核对量价历史；涨跌停分区可按区间、板块、事件和形态过滤，导出完整研究或筛选结果。

更新失败会保留已有数据及原日期；历史缺口不会补零。盈利收益率与国债收益率需要同日配对，缺失会断线并中止穿越确认，历史分位不是上涨概率。详见 [大盘体检](../docs/market_health.md)、[涨跌停研究](../docs/market_limits.md) 与 [盈利收益率模型](../docs/market_return_cost_research.md)。

### 条件选股与短线大屏

条件选股的高级条件默认折叠，可组合维度和形态标签；新增 N字反转、倍量过左峰、均线粘合、箱体突破、老鸭头和强势趋势，结果显示对应价位、量能或事件间距。条件只描述截至最新有效日线的状态，数据不足时不制造命中。涨跌停研究复用相同标签，已有区间快照需“更新区间数据”后重算。定义见 [技术形态说明](../docs/screener_patterns.md)。

短线大屏各来源独立更新，点击板块、股票、信号矩阵或盘口事件可查看来源及关联明细。今日视图仅展示有效当日记录，历史日只读已有归档；悬停或聚焦可暂停滚动，也可关闭动效。通过顶部按钮打开时，“返回”保留原页面状态。大单监控是已采集盘口异动，不是完整逐笔委托清单。详见 [短线大屏说明](../docs/short_term_screen.md)。

### 投资组合

侧栏「投资组合」默认可用。点击「＋ 新建组合」可从空白开始，也可在「条件选股」点击「带入投资组合」沿用已选条件。点击内置组合会应用其条件并执行选股，修改后可另存为自己的组合。

1. 设定持有期和板块条件，在下方勾选形态标签与高级条件。需要两套策略时，从「添加策略」选择空白策略、内置单策略或已保存的单策略。
2. 切换 A、B 分别编辑名称、条件和持有期。设置 A 的权重后，B 自动分配剩余本金。两个子账户独立计算，同一股票在选股结果中合并为一行。
3. 点击「保存组合」或「另存为」。已保存的自定义组合可更新、重命名、复制和删除。修改条件后需要重新筛选或计算，恢复上次回测会带回计算时的条件和日期。
4. 点击「计算胜率」查看收益曲线、月度表现、2/3/5/10 日持有期对比和逐笔明细。已算出的胜率可点击查看对应策略的交易。组合保存在本机数据库，回测仅保留最近一次成功的完整报告，不会向模拟盘或券商下单。

默认回测最近三个月，本金 10 万元，往返成本 0.20%。按交易日使用当时可用的全市场历史，至少需要 21 根连续收盘记录。信号次日收盘模拟买入，买入后第 N 个交易日收盘退出。涨停或无有效买价跳过，跌停或停牌顺延。每日每个子账户最多分配前日净值的 1/(N+1)，按候选等额分配。按比例记账，未模拟整手、最低佣金或滑点。

胜率按扣费后盈利笔数除以已平仓笔数计算，组合收益按初始权重合并。缺少历史数据时请核对实际截止日及「数据覆盖与计算说明」。勾选「按需补齐历史」才会尝试通过现有数据源补齐行情和资金等数据，无法还原的热点快照保留缺口。历史表现不代表未来收益。

### 股票日记

1. 在月历选择日期，或通过日期输入框指定归属日，写下观察、判断及证伪条件；输入 `@` 后按代码或名称选择股票，快照异步补充，不阻塞写作。
2. 检查行情来源与实际时间后保存。正式保存会冻结正文与已捕获快照；浏览器本地草稿只用于恢复未完成编辑，不等同已经入库。
3. 按关键词、股票名称/代码及板块名称组合查找记录，打开原文追加复盘，或导出 Markdown。模糊搜索采用文字片段匹配，板块按保存时快照检索。

选择过去日期补写或未来日期写计划，只改变日记归属日，不会重建历史行情或生成未来数据。已保存记录保存在本机 SQLite，重新打开不会被最新报价覆盖，设备之间不自动同步。详见 [股票日记设计与边界](../docs/stock_journal_design.md)。

### K-line Prediction Console

1. **Load data**: Select financial data file from data directory
2. **Load model**: Select Kronos model and computing device
3. **Set parameters**: Adjust prediction quality parameters
4. **Select time window**: Use slider to select 400+120 data point time range
5. **Start prediction**: Click prediction button to generate results
6. **View results**: View prediction results in charts and tables

## 🔧 Prediction Quality Parameters

### Temperature (T)

- **Range**: 0.1 - 2.0
- **Effect**: Controls prediction randomness
- **Recommendation**: 1.2-1.5 for better prediction quality

### Nucleus Sampling (top_p)

- **Range**: 0.1 - 1.0
- **Effect**: Controls prediction diversity
- **Recommendation**: 0.95-1.0 to consider more possibilities

### Sample Count

- **Range**: 1 - 10
- **Effect**: Generate multiple prediction samples
- **Recommendation**: 2-3 samples to improve quality

## 📊 Supported Data Formats

### Required Columns

- `open`: Opening price
- `high`: Highest price
- `low`: Lowest price
- `close`: Closing price

### Optional Columns

- `volume`: Trading volume
- `amount`: Trading amount (not used for prediction)
- `timestamps`/`timestamp`/`date`: Timestamp

## 🤖 Model Support

- **Kronos-mini**: 4.1M parameters, lightweight fast prediction
- **Kronos-small**: 24.7M parameters, balanced performance and speed
- **Kronos-base**: 102.3M parameters, high quality prediction

## 🖥️ GPU Acceleration Support

- **CPU**: General computing, best compatibility
- **CUDA**: NVIDIA GPU acceleration, best performance
- **MPS**: Apple Silicon GPU acceleration, recommended for Mac users

## ⚠️ Notes

- `amount` column is not used for prediction, only for display
- Time window is fixed at 400+120=520 data points
- Ensure data file contains sufficient historical data
- First model loading may require download, please be patient

## 🔍 Comparison Analysis

The system automatically provides comparison analysis between prediction results and actual data, including:

- Price difference statistics
- Error analysis
- Prediction quality assessment

## 🛠️ Technical Architecture

- **Backend**: Robyn 0.84+ (Python)，入口 `webui/robyn_app.py` → `run_server()`
- **Frontend**: Jinja2 模板 + 原生 JavaScript + `webui/static`
- **Charts**: Plotly.js
- **Data processing**: Pandas + NumPy
- **Storage**: 本地 SQLite（`data_store/`）
- **Model**: Hugging Face Transformers

## 📝 Troubleshooting

### Common Issues

1. **Port occupied**: `KRONOS_PORT=7071 python run_robyn.py`（或先杀掉占用的旧后端进程；报错信息里会提示）
2. **Missing dependencies**: Run `pip install -r requirements.txt`
3. **Model loading failed**: Check network connection and model ID
4. **Data format error**: Ensure data column names and format are correct

### Log Viewing

Detailed runtime information will be displayed in the console at startup, including model status and error messages.

## 📄 License

This project follows the license terms of the original Kronos project.

## 🤝 Contributing

Welcome to submit Issues and Pull Requests to improve this Web UI!

## 📞 Support

If you have questions, please check:

1. Project documentation
2. GitHub Issues
3. Console error messages

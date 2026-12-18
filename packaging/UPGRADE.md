# Lumo Trade 升级内容说明

本文件记录安装包的升级内容、兼容性与发布流程，由 `packaging/version.json` 的 `notes_file` 引用。
完整功能变更见 [CHANGELOG](../CHANGELOG.md)，安装和运行方法见 [README](../README.md#快速开始)。

## v2.2.1 · 2026-12-18

修复发布任务检出 Git 标签时的冲突。v2.2.0 未生成正式安装包，可从之前的版本直接升级到本版。

## v2.2.0 · 2026-12-18

- 安装包与 Git 发布标签采用同一版本，设置页可查看当前版本、正式版更新记录和本机适用的安装包。
- 新增分周期选股、投资组合和全市场历史胜率回测。报告支持对照沪深 300，查看超额收益、风险指标与资金使用情况。
- 模拟盘可从机会榜、投资组合及选股条件跟单。升级后可在后台配置中核对跟单来源、单票金额和持有天数。
- 悬浮智能体支持跟随页面、指定菜单和全局查询，支持自定义模型供应商和协议测试。

## v2.1.9 · 2026-12-05

发布标签为 `v2.1.9`，桌面 bundle 版本为 `1.1.6`，后端使用 Robyn，CI 默认打包 `lite` 依赖。

- 新增大盘体检、板块深度、融资风险、资金参与者、宏观经济、金融衍生品、涨跌停研究与市场关系网络。
- 宏观模块新增A股盈利收益率与国债收益率比较、利差历史分位和穿越事件；参考点位不代表目标价。
- 新增短线作战大屏、股票日记月历、冻结行情快照和追加复盘；条件选股扩展至24项技术形态。
- 修复桌面冻结环境评分归零、动态权重生效、历史价格与回测口径、数据日期及局部刷新问题。
- macOS镜像通过 `hdiutil` 构建并校验；三平台构建前运行离线市场与浏览器回归。

### 升级与数据

升级前彻底退出应用，建议先在“后台配置 → 数据与模拟盘”导出 SQLite 备份，再安装对应芯片或系统的安装包。
用户数据位于 macOS 的 `~/Library/Application Support/com.lumo.trade/` 或 Windows 的
`%APPDATA%\com.lumo.trade\`，不随安装包替换。自选股继续使用 `config/watchlist.json` 及其备份机制；
数据库结构由启动迁移处理，股票日记保存在本机数据库中，浏览器草稿不等同于已保存记录。

公共研究基线仅用于首次初始化，页面保留其真实日期。首次使用请核对来源状态，并按需更新相关分区；
新增选股形态需重新计算，已有涨跌停区间快照可通过“更新区间数据”重建。
历史错误评分报告不会自动恢复，安装后需重新运行机会挖掘。`lite` 安装包不含 Kronos 模型推理依赖。

## 版本与产物约定

正式构建由 Git 标签决定版本，安装包使用去掉 `v` 前缀的数字部分。发布时无需修改项目清单和锁文件。
本地通过 `npm run desktop:build` 构建时，优先读取 `KRONOS_RELEASE_VERSION`，其次读取当前提交的标签或版本分支。
无版本信息时，设置页显示“开发版”，不自动判断是否需要升级。

当前 `.github/workflows/build.yml` 构建 macOS Apple Silicon、macOS Intel 和 Windows x64：

| 推送目标 | 产物位置 | 保留时间 |
| --- | --- | --- |
| 普通分支 | Actions 的 `Lumo-平台-test` Artifacts | 7天 |
| `main` | Actions 的 `Lumo-平台-release` Artifacts | 14天 |
| `v*` 标签（兼容历史 `V*`） | 正式 Artifacts；全部平台构建成功后上传 GitHub Release | Artifacts 14天，Release附件另行保留 |

macOS发布 `.dmg`（`aarch64` / `x64`），Windows发布 `.exe` 和 `.msi`。
CI不发布独立 `.app` 目录，应用已包含在DMG中；Linux暂未启用。
`packaging/version.json` 的 `artifact_template` 供独立打包脚本使用，CI安装包名称由Tauri及DMG脚本生成。

## 发布流程

1. 汇总上一发布标签以来的改动，更新 CHANGELOG、README 和相关功能说明，确认版本号与日期。
2. 使用已安装项目依赖的 Python 运行 `python scripts/check_market_regressions.py`，并执行本次功能的专项测试。
   浏览器验收首次需要 `python -m playwright install --only-shell chromium`。
3. 提交源码、测试和文档，合并到 `main`，在该提交创建小写版本标签并推送 `main` 和标签。
4. 检查该标签对应的离线验收、三个平台构建与发布任务；只有 Release 附件齐全后才算安装包发布完成。

## 历史：1.0.0

初始独立打包脚本使用 `Kronos_v1.0.0_平台_时间戳` 命名。该命名属于早期打包流程，
不用于当前 Tauri CI 的发布标签与安装包对应关系。

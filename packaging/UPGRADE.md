# Lumo Trade 升级内容说明

本文件记录安装包的升级内容、兼容性与发布流程，由 `packaging/version.json` 的 `notes_file` 引用。
完整功能变更见 [CHANGELOG](../CHANGELOG.md)，安装和运行方法见 [README](../README.md#快速开始)。

## v2.2.0 · 2026-12-10

开发分支为 `v2.2.0`，桌面 bundle 版本为 `1.1.7`。

- LLM 启用且配置 API Key 后，桌面菜单和短线大屏提供可拖动的悬浮智能体桌宠；默认查询全部已接入数据集，停在菜单、短线面板/详情或个股工作台/K线弹窗时优先当前区域。
- 个股弹窗上下文会带入股票代码、工作台模块及可用日期；区域模式由后端白名单收窄，只调用对应的只读技能，回答附实际数据日期、来源、覆盖及缺失说明。
- 短线大屏专有盘口、涨跌停、人气、板块关系与新闻数据，及股票日记正文、期指明细、模拟盘台账和报告正文尚未接入问答。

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

Git 发布分支/标签版本与桌面 bundle（`1.1.7`）独立维护；安装包文件名使用 bundle 版本，应以对应的 Git 发布标签区分源码版本。
如需调整 bundle，须同步 `package.json`、`package-lock.json`、`src-tauri/Cargo.toml`、
`src-tauri/Cargo.lock`、`src-tauri/tauri.conf.json` 和 `packaging/version.json`。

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

# Origin MCP Universal

**v0.2.0 · Windows · 通用 Origin MCP**

GitHub 仓库：<https://github.com/Beyondoooars/origin-mcp-universal>

一个通用 MCP 服务：通过本机 OriginLab Origin 读取实验表格、创建/编辑科研图、用**实际 Origin 回读**确认样式、导出图片，并保存可继续编辑的 `.opju`。不绑定特定客户端，可在任何支持 stdio 的 MCP 客户端或统一 MCP 管理工具中部署。

> 只在 Windows 上的 **Origin 2026b（COM 报告 10.350229）** 真机验收过。其他 Origin 版本、macOS/Linux 未验证。

![验收样例：带符号折线图，蓝色、线宽 2、符号 7.5](examples/basic/iv_curve.png)

## v0.1 能做什么

- 读入 CSV / TSV / TXT / XLSX（首行表头）为新的 Origin 工作簿，并回读列名、类型、范围、非空数与小段预览。
- 创建 `line`、`scatter`、`line_symbol`、`column` 图；给已有图添加曲线。
- 改坐标轴标题/范围/刻度类型（linear、log10）、显示或隐藏图例；改曲线颜色、线宽、符号大小。
- 导出 PNG / PDF / SVG。width 对三种格式都生效：PNG 是像素宽度；SVG 写入 `width` 属性；PDF 按 300 dpi 换算页面尺寸（width=600 → 144 pt）。PDF/SVG 只校验文件头。
- 把真实 Origin 图内嵌回 MCP 结果预览；保存并重新打开 `.opju` 验证。
- 所有输出是统一的 `{ok: true, data: ...}` 或 `{ok: false, error: {code, message, recoverable, next_actions, details?}}`；失败同时在 MCP 协议层标记 `isError: true`。全部 12 个工具提供 `ToolAnnotations` 与字段级 JSON Schema 描述。写操作之后都做读回/文件检查；不拿“调用没报错”当成功。

**不在 v0.1 范围**：3D/曲面、矩阵、非线性拟合/统计分析、批处理脚本、任意 LabTalk 执行、字体/图例排版细节、样式模板。曲线样式目前限一个图层内整条曲线，不支持按点设色等高级设置。

## 安装与运行

先决条件：Windows、已安装且至少有可用授权的桌面版 Origin 2026b、使用隔离虚拟环境或 `uv tool` 运行（不需要改动全局 Python）。

### 推荐方式：用 `uv tool install` 独立托管运行态

```powershell
# 从本地源码目录安装为独立托管工具（不含开发测试依赖，与源码开发解耦）
uv tool install --python 3.13 .\origin-mcp-universal
# 后续修改源码后平滑升级：
# uv tool install --reinstall --python 3.13 .\origin-mcp-universal

origin-mcp-universal --version   # 0.2.0
origin-mcp-universal --doctor    # 连接 Origin 并打印实际状态
```

### 开发与测试环境：`uv sync`

```powershell
cd origin-mcp-universal
uv sync --python 3.13
.venv\Scripts\origin-mcp-universal.exe --version   # 0.2.0
.venv\Scripts\origin-mcp-universal.exe --doctor    # 连接 Origin 并打印实际状态
```

依赖：`mcp>=1.25,<2`、`pydantic>=2.10,<3`、`pandas`、`openpyxl`、`xlrd`、`pillow`、`originpro>=1.1.15,<1.2`、`pywin32`。锁定文件见 [uv.lock](uv.lock)，运行依赖快照见 [requirements-tested.txt](requirements-tested.txt)（实测环境：mcp 1.30.0、pydantic 2.14.4、originpro 1.1.15、Python 3.13.13）。

任何 MCP 客户端只要支持 **stdio**，把启动命令指向该可执行文件、不需要参数即可发现 12 个 `origin_*` 工具（工具名可能被客户端加上服务前缀）。本服务只提供 tools，不提供 resources/prompts。

## 接入 MCP 客户端

在任意支持 **stdio** 的 MCP 客户端（或统一 MCP 管理工具）中注册该命令即可，无需额外命令行参数：

```json
{
  "mcpServers": {
    "origin-mcp-universal": {
      "command": "C:\\Users\\<you>\\.local\\bin\\origin-mcp-universal.exe",
      "args": [],
      "env": {
        "ORIGIN_MCP_CALL_TIMEOUT": "300"
      }
    }
  }
}
```

也可以指向项目 `.venv\Scripts\origin-mcp-universal.exe` 或直接通过虚拟环境里的 Python 启动：`python -m origin_mcp_universal`。建议将客户端侧的工具调用超时与 `ORIGIN_MCP_CALL_TIMEOUT` 同步设为 `>= 300` 秒，以便首次启动 Origin 或导出大图时有充足余量。

**可选 Skill**：仓库自带一份通用操作指南 [skills/origin-plotting/SKILL.md](skills/origin-plotting/SKILL.md)，可按所用客户端的 Skill 机制导入或链接，用于指导模型按步骤调用工具、何时先征求确认以及如何判完成。

### 环境变量

| 变量 | 默认值 | 作用 |
|---|---|---|
| `ORIGIN_MCP_ALLOWED_ROOTS` | 未设置（不限制） | 只允许指定根目录下的输入和输出路径；Windows 多个路径用 `;` 分隔。 |
| `ORIGIN_MCP_CALL_TIMEOUT` | `120` 秒 | 单个 Origin 调用的内部等待上限，可在客户端的 `env` 配置中调整（如 `300`）。 |
| `ORIGIN_MCP_STATE_DIR` | `%LOCALAPPDATA%\origin-mcp-universal` | 日志和 `preview/` 预览图所在目录。 |
| `ORIGIN_MCP_PREVIEW_KEEP` | `50` | `preview/` 目录自动保留的最新预览 PNG 数量上限；设为 `0` 关闭自动清理。 |
| `ORIGIN_MCP_LOG_LEVEL` | `INFO` | 日志级别。 |

## 12 个工具

| 工具 | 用途 |
|---|---|
| `origin_help(topic?)` | 本地文本帮助，不启动 Origin。topic：overview / workflow / plotting / styling / troubleshooting。 |
| `origin_status()` | 连接 Origin（首次会启动它），返回版本、工作簿/图列表、超时和允许根目录。 |
| `origin_import_table(path, book_name?, excel_sheet?, delimiter?, preview_rows=5)` | 读本地表格为新工作簿，返回实际工作簿短名与预览。 |
| `origin_inspect_worksheet(workbook, sheet?, preview_rows=8)` | 读已有工作表的行数、列名、类型、数值范围、预览。 |
| `origin_plot(workbook, x_column, y_column, sheet?, plot_type="line", graph_name?, replace=false)` | 新建图；返回图短名、plot_index 和实读图层状态。 |
| `origin_add_plot(graph, workbook, x_column, y_column, sheet?, plot_type="line")` | 给已有的图加曲线。 |
| `origin_inspect_graph(graph)` | 回读图层坐标轴、范围、scale、曲线数及每条曲线的颜色/线宽/符号。 |
| `origin_style_graph(graph, x_label?, y_label?, x_min?, x_max?, y_min?, y_max?, x_scale?, y_scale?, legend?)` | 改第 0 个图层的轴和范围、linear/log10、图例。 |
| `origin_style_plot(graph, plot_index=0, color?, line_width?, symbol_size?)` | 改一条曲线（0 起始）的颜色、线宽、符号大小。 |
| `origin_export_graph(graph, file_path, fmt="png", width?, overwrite=false)` | 导出 PNG/PDF/SVG 到**绝对路径**，检查文件签名/大小/PNG 尺寸。 |
| `origin_view_graph(graph, width=1200)` | 导出临时 PNG 并把图片内嵌到 MCP 结果，同时返回元数据。 |
| `origin_save_project(file_path, overwrite=false)` | 保存可编辑的 `.opju`（绝对路径），验证文件存在且非空。 |

典型顺序：`origin_status → origin_import_table → origin_inspect_worksheet → origin_plot → origin_view_graph → origin_style_graph / origin_style_plot → origin_view_graph → origin_export_graph → origin_save_project`。细节见 [skills/origin-plotting/SKILL.md](skills/origin-plotting/SKILL.md) 或 `origin_help("workflow")`。

## 安全与验证约定

- 输入和输出都要求**绝对路径**；可选 `ORIGIN_MCP_ALLOWED_ROOTS` 限定根目录。输出不会自动建父目录。
- 同名工作簿/图默认报错；`replace=true`、`overwrite=true` 只有用户明确同意才用。文件存在时默认 `file_exists`，不静默覆盖。
- 不暴露任意 Python、LabTalk 或文件执行工具。轴标题通过标签对象的 Text 属性写入、颜色先在服务内解析成 RGB，用户文本不会拼进 LabTalk 命令；导出路径含 `%` 或 `$(` 时拒绝（Origin 导出命令会替换它们）。预览和日志只写到状态目录。
- 内部：工具在线程中执行，MCP 事件循环不会被 Origin 调用卡住；一个专用 COM 线程串行处理所有 Origin 调用。Windows 命名互斥量 `Local\origin-mcp-universal-com` 只在**使用它的进程之间**串行（本服务的多个实例），管不到用户手动操作或别的脚本。上一个持锁进程异常退出时，本次结果带 warning，`origin_status.abandoned_lock_count` 计数。缓存的 Origin 连接失效（如 Origin 被关闭后重开）时自动重连，结果带 warning，`reconnects` 计数。首次调用才连接；`origin_help` / 工具列表不启动 Origin；服务不退出/关闭用户 Origin，仅释放自己的连接。
- 读回看得见的才说成功：PNG 用 Pillow 开图验宽高；导出和保存都比对文件是否真的写入（覆盖时必须变化）；导入核对非空数量和数值列的值；样式工具把每个请求字段和读回值比对，不一致返回 `style_not_applied`。
- 失败不留半成品：`replace=true` 先建好新图再删旧图，加曲线失败时删掉新建的空图并保留旧图；导入写入失败时删掉本次新建的工作簿；`origin_style_plot` 写到一半失败时回滚已改字段。
- `origin_save_project` 按 Origin 的“另存为”语义工作：保存后当前工程关联到新文件（返回 `project_now_points_here: true` 和 warning），之后在 Origin 里直接保存会写到这个新文件。

## 实测与证据（2026-12-18）

| 检查 | 结果 |
|---|---|
| 离线单元测试（数据读取、路径守卫、信封、串行 worker、工具注册、ToolAnnotations / JSON Schema / `isError` 语义、预览图滚动清理、模拟 Origin 引擎校验与回滚） | **49 passed**（0 warning） |
| 真机一次会话全流程：CSV → import → inspect → plot → inspect → style_graph → style_plot → view → export PNG → save OPJU，再独立 reopen | **通过**；Origin 10.350229；图 Graph1 / Acceptance131；1200×850 PNG、26224 B OPJU（本次），再次打开后图、轴标题、范围、color #0072b2、线宽 2.0、符号 7.5 都还在 |
| 官方 Python MCP SDK 的真实 stdio 冒烟 | **通过**；恰好 12 个工具（含 `ToolAnnotations`）；`origin_help`、错误调用 `isError=True`、`origin_status`、`origin_view_graph`（text+image 两块） |
| Origin 控制台入口 --version / --doctor | **通过**；0.2.0 / connected: true（v0.2.0 复验） |

可核查文件： [验收摘要](examples/basic/acceptance_summary.json)、[样例 CSV](examples/basic/iv.csv)、[最终 PNG](examples/basic/iv_curve.png)。


## 已知限制（v0.2.0）

- **曲线对象偶发读不全（根因未定）**：曾在反复探测中见到 Origin 报告的曲线数为 1、集合枚举却返回 0 条，之后未再复现。v0.1.1 起 `origin_inspect_graph` 的 `plot_count` 是 Origin 报告的数，`enumerated_plot_count`、`plots_complete` 和枚举异常会如实给出；枚举不全时尝试逐项读取并校验（只用于只读元数据），`origin_style_plot` 仍返回 `plot_metadata_unavailable` 且**不修改**。页面级操作（status / view / export / save）不受影响。遇到时：保存工程 → 在 Origin 重新打开 → 再逐条改样式。
- **重负载后坐标轴范围可能不生效（机制未定）**：压测中见过一次。现在会返回 `style_not_applied`，`details.axis_rescale` 给出 Origin 的轴重缩放模式供排查。
- PDF/SVG 只校验文件头，不解析版式；6 条各 1 万点的曲线导出 SVG 约 12 MB/个。
- Windows 专属，且 Origin 是交互应用；有未处理对话框时可能触发 `origin_timeout`。超时是可能仍在 Origin 执行的不可取消 COM 调用；在它结束前，后续调用会排队（错误里的 `details.running_job` 指出是哪个调用）。
- Origin 被关闭后重开的自动重连只有离线测试，未在真机上关闭 Origin 验证。
- `origin_view_graph` 的预览 PNG 保存在状态目录的 `preview/` 下，默认仅保留最新 50 张（可通过 `ORIGIN_MCP_PREVIEW_KEEP` 调整，设为 `0` 关闭自动清理）。
- 导入时文本列不改列的 X/Y 属性，沿用 Origin 默认；是否会出现两个 X 列未验证。
- 其他 Origin 版本及其他第三方 MCP 客户端未逐一做端到端验收。
- `origin_import_table` 的工作簿短名由 Origin 生成（可能截短），**以返回的 `workbook`/`graph` 为准**。为了可直接用长名，服务在写入后显式设置工作簿的 long name 并以实际读回值返回。超过 80 字符的名字会截短并带 warning。

## 开发与重跑

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe scripts\mcp_stdio_smoke.py    # 需有真机 Origin 和名为 Graph1 的图
.venv\Scripts\python.exe scripts\live_acceptance.py   # 会往当前 Origin 工程添加测试工作簿/图
```

- [src/origin_mcp_universal/server.py](src/origin_mcp_universal/server.py)：FastMCP 工具层与统一信封。
- [service.py](src/origin_mcp_universal/service.py)：参数校验、路径检查、业务编排。
- [engine.py](src/origin_mcp_universal/engine.py)：Origin COM / originpro 调用、实读回读。
- [worker.py](src/origin_mcp_universal/worker.py) + [locks.py](src/origin_mcp_universal/locks.py)：专用线程和跨进程互斥。
- [tests/](tests/)：49 个离线单元测试。

## 许可

本项目 MIT — 见 [LICENSE](LICENSE)。设计调研时参考过 MIT 开源项目，署名与各自许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。依赖库不随本项目打包；它们各自的许可证随安装包提供。

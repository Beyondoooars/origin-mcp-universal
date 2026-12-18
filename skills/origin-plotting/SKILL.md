---
name: origin-plotting
description: 用本机 OriginLab Origin 把实验表格画成科研图并交付可编辑 OPJU。用户要求用 Origin 绘图、画折线图/散点图/柱状图/带符号曲线、改坐标轴/字号/图例/配色、重画或导出 PNG/PDF/SVG、保存 OPJU 时使用。也用于检查已有 Origin 图。Use when the user asks to draw scientific figures in Origin, plot data, style a graph, export a figure, or save an editable .opju; includes 中文 绘图 画图 折线图 散点图 柱状图 导出 科研作图。
---

# Origin Plotting（通用 Origin 绘图 skill）

目标不是只让 Origin 返回“成功”，而是交出一张**真正看过、可继续编辑**的图。

## 前置条件

- Windows 上的 Origin 2026b（本流程只在该版本实测），以及已接入的 Origin MCP（`origin_*` 工具）。
- 若所用客户端对工具按需发现或折叠，先搜索发现 `origin_*` 工具再调用；工具名可能带 `<server>__` 前缀。
- 不确定工具参数时调用 `origin_help`（不用连接 Origin）。

## 工作流（逐步执行，直到完成判据）

1. **看当前状态**：调用 `origin_status`。确认返回 `ok: true`、`connected: true`，并看 `workbooks` / `graphs` 的短名称。
   - 完成判据：拿到当前 Origin 版本和实际存在的名字，不猜 `Book1` / `Graph1`。

2. **导入或查看数据**：新数据用 `origin_import_table(path=绝对路径, book_name=..., preview_rows=5)`；已有工作簿用 `origin_inspect_worksheet(workbook, sheet, preview_rows=8)`。
   - 完成判据：看到列名、`kind`（number/text）、行数和非空数；确认要画的 x/y 是 number 列。
   - 支持 CSV / TSV / TXT / XLSX，第一行是表头。已有同名工作簿会被拒绝：换 `book_name`，不要硬覆盖。
   - 默认第一个数值列是 X、其余数值列为 Y；文本列暂不能绘图。

3. **创建图**：`origin_plot(workbook=..., sheet=..., x_column=..., y_column=..., plot_type=..., graph_name=...)`。`x_column`/`y_column` 可传列名或 0 起始列号；`plot_type` 是 `line`、`scatter`、`line_symbol` 或 `column`。
   - 必看返回值：`graph` 是短名称（如 `Graph1`），后续工具优先用它；`plot_index` 是 0 起始的曲线编号。
   - 同名的图默认报错。只有用户明确同意删除旧图时才用 `replace=true`。给已有图加第二条曲线用 `origin_add_plot`。
   - 完成判据：`layers[0].plot_count` 增加到预期数量，且返回的是当前 Origin 的实读状态。

4. **马上回看**：调用 `origin_view_graph(graph, width=1200)`，它会返回内嵌 PNG 和文本元数据。
   - 完成判据：看图检查轴标题、图例、数据是否被裁切、是否为空图。图没看清就不要直接导出交付。

5. **按需改样式**：
   - `origin_style_graph(graph, x_label=..., y_label=..., x_min=..., x_max=..., y_min=..., y_max=..., x_scale='linear'|'log10', y_scale=..., legend=True|False)` —— 改第 0 层的轴标题、范围、刻度类型、图例。
   - `origin_style_plot(graph, plot_index=0, color='#0072B2', line_width=1.5, symbol_size=7)` —— 改某一条曲线的颜色、线宽、符号大小。颜色用 `#RRGGBB`、`#RGB` 或 Origin 内置颜色名（如 `Navy`）。
   - 两个样式工具都会逐项读回；有任何字段没生效会返回 `style_not_applied`（`details.mismatches` 列出差异），不会给 `ok:true`。
   - 样式改完再次 `origin_view_graph`，确认视觉结果。完成判据：数值/边界在返回快照中正确，图片里能看到变化。

6. **导出**：`origin_export_graph(graph, file_path=用户指定的绝对路径, fmt='png', width=1200)`。
   - 路径必须绝对；无后缀会自动补。已存在文件默认拒绝，只有用户允许覆盖时才传 `overwrite=true`。
   - 完成判据：返回 `ok: true` 且 `verified: true`、`bytes>0`；PNG 应同时有 `width`/`height`。失败时不要对用户说已导出。

7. **保存可编辑工程**：`origin_save_project(file_path=绝对路径.opju, overwrite=...)`。
   - 完成判据：返回 `verified: true` 且文件 `bytes>0`。保存不会关闭 Origin。
   - 保存按“另存为”处理：返回 `project_now_points_here: true` 时，Origin 当前工程已关联到这个新文件，要在回复中告诉用户。
   - 最终给用户的路径用工具实际返回的绝对路径。

## 规则与常见错误

- 所有路径传**绝对路径**（服务的工作目录不固定）。相对路径会被拒绝。
- 返回的 JSON 都有 `ok`。`ok:false` 时读 `error.code`、`message`、`next_actions`；不要假装成功。
- `origin_timeout`：Origin 可能被 modal 对话框阻塞，或另一进程在用它。别立即重试写操作；先看 Origin 窗口、调用 `origin_status`。
- `plot_metadata_unavailable`：Origin 报告的曲线数（`plot_count`）多于实际能读到的曲线对象（`enumerated_plot_count`，`plots_complete=false`）。图仍可用 `origin_view_graph` / 导出 / 保存；需要逐条改样式时，保存后在 Origin 重新打开工程再试，勿编造已修改。
- `style_not_applied`：部分样式没在 Origin 里生效。按 `details.mismatches` 如实告诉用户哪些字段没改成；坐标轴范围问题附带 `details.axis_rescale`。
- `origin_timeout` 的 `details.running_job` 表示还在 Origin 里运行的调用；等它结束再重试。
- `origin_status` 的 `graphs[].layers` 是层数，不等于曲线数；精确看 `origin_inspect_graph` 的 `plot_count`。
- 绝不在未获同意时用 `replace=true`，不覆盖已有导出文件或已有 `.opju`。
- 不声称做过没做的视觉确认；用户问“画好了没”之前，应有成功回读 + 看图结果。
- 不凭记忆编 LabTalk、不伪造参数；需要额外能力就说明 v0.1 不支持。

## 最小示例

```text
origin_status
origin_import_table(path="D:\\Data\\iv.csv", book_name="IVData")
origin_inspect_worksheet(workbook="IVData", preview_rows=5)
origin_plot(workbook="IVData", x_column="Voltage", y_column="Current", plot_type="line_symbol", graph_name="IV Curve")
origin_view_graph(graph="Graph1", width=1200)
origin_style_graph(graph="Graph1", x_label="Voltage (V)", y_label="Current (A)", legend=True)
origin_style_plot(graph="Graph1", plot_index=0, color="#0072B2", line_width=1.5, symbol_size=6)
origin_view_graph(graph="Graph1")
origin_export_graph(graph="Graph1", file_path="D:\\Data\\iv_curve.png", fmt="png", width=1200)
origin_save_project(file_path="D:\\Data\\iv_curve.opju")
```

具体列名、短图名、工作簿名以每次工具返回为准；示例只是形状，不是固定名字。

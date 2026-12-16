---
name: source-mapped-scatter
description: 生成和核对可编辑科研散点图或显式等宽直方图；逐点或逐箱溯源，不替代原工单。
---

# 从真实数据生成可核对的科研图

## 先分流：关系 vs 分布
- 真实工单要两列数值的关系图：用散点图和独立整份交付验收，下文详述。
- 真实工单要一列数值的直方图且给出明确等宽箱边：用直方图分支，不能拿关系图替代分布。边界必须有题面/负责人认可的依据，不默默猜测。bin_edges 用十进制字符串，左闭右开，最后一箱右闭。支持 CSV、有真实 x 单位及可选稳定来源 ID，保留缺失/越界理由，不用“密度”偷换计数。示例 examples/histogram-binding.json 仅说明接口。

    python -B /skills/weekly-skill/hist_delivery.py --case CASE --task TASK --source CSV --binding HIST_SPEC --output NEW_DIR
    python -B /skills/weekly-skill/histogram.py verify CSV HIST_SPEC OUTPUT

直方图路径输出 figure.svg、bins.csv、row-map.csv、unplotted.csv、caption.md、audit.json、复跑材料和基础 result.json；核验从源数据走独立逐箱扫描。不将散点整份 gate 或散点 PNG 预览器强套到直方图。

若实际工单要求 PNG 检阅件，必须按独立审过的工单参数追加 `--preview-spec REVIEWED_PREVIEW.json --font FONT_FILE`，不能只把文件名补进结果 JSON。规格为 width_mm（等于实际直方图绑定宽度）、dpi、min_pt、font_sha256。真实产物 PNG 会解码、按明确尺寸和 DPI 核验，从源表复查 SVG 后重新渲染比像素；仅哈希一致不算通过。独立重验用：
    
    python -B /skills/weekly-skill/hist_preview.py verify SOURCE BINDING OUTPUT REVIEWED_PREVIEW.json FONT_FILE

SVG-only 对照不需要 Pillow。PNG 场景若缺依赖、实际工单更复杂或未给可信字体，则明确 partial，不能谎称合格。字体可来自环境，未验证的 CJK 字形、色盲及出版适用性不可据此承诺。直方图工作流只自动接受已实现的显式结构约束；对原 output_contract 里无法解释的约束返回 incomplete，不去掉原字段骗通过。
如果工单要求非等宽、密度、分组箱线或正式导出，按真实题面另做并读回；未做的只能如实报告部分完成。

## 散点图细节

读 /input/case.json、task.md、原始数据和字典，不依题名猜变量、单位、分组或统计结论。仅适合工单允许两数值变量关系图的情形；其他指定图型、误差线、推断或格式另按工单实现或如实标不完整。写 JSON 显式绑定 x/y 的 column、label、unit（无量纲为 1）；只在明确要求时将 scale 设为 log10。分组用 group.column 与字典 labels，行语义不清不猜。CSV、TSV 或 SQLite（sqlite.table、唯一 sqlite.row_id）可读，只读不改源。示例是合成，绝不替代平台输入。图上每个符号对应一条合格来源记录，无拟合、填充或删改；未绘原行保留在账表里。

    python -B /skills/weekly-skill/chart.py render SOURCE SPEC FRESH_OUTPUT
    python -B /skills/weekly-skill/chart.py verify SOURCE SPEC FRESH_OUTPUT

输出可编辑 figure.svg、plot-data.csv、caption.md、audit.json、基础 result.json。verify 从原表复核图上的点、轴和图例。真实输出契约是准绳，按任务补充所需源代码、spec、图注、渲染件和证据，不用基础 JSON 冒充未核实的官方结果。若要一栏小图可显式设 layout=one_column（最多两组），其他用 standard。使用可取得且已人工确认字形的字体，在需要 PNG 时另外执行：

    python -B /skills/weekly-skill/preview_png.py SOURCE SPEC OUTPUT FONT --width-mm 85 --dpi 300 --min-pt 6

此入口需要 Pillow。它会从已核对的 SVG 实际栅格化并读回像素、DPI、字号与文本边界；不靠改标签增加真实细节。宽度、DPI、字号从题面读取，示例数字不是通用期刊标准。如果版面/字体/范围没真正满足要求，不将未测条件标为已通过。高基数小变动用明确共享偏移避免相同轴标签，必要时拒绝在浮点投影中无法区分的两个值；不自动换单位。超窄版不够可读则改版，不压缩字体来制造通过。

## 整份交付验收（v0.4，优先执行）
若工单是本工具支持的一张散点图，先由原工单独立确认必须的文件和 result 字段，写外置 checklist，绑定原 case/task/source 的 SHA-256。不能从已经生成的结果抄出一份验收需求。格式和限制见「验收说明.md」，Pillow 可用时对 PNG 逐像素重复渲染。只用真实工单参数。

    python -B /skills/weekly-skill/deliver.py --case CASE --task TASK --source SOURCE --binding BINDING --checklist CHECKLIST --output NEW_DIR [--font EXPLICIT_FONT]

此入口生成图、逐点对账、图注、已实际执行的脚本与绑定和重跑说明；逐项验原工单、几何、实际落盘、图注及可选 PNG，不足返回非零。固定复跑文件名 binding.json、chart.py、REPLAY.md；需要 PNG 时还需要 preview_png.py。格式不适用时不要判“已完成”，按原题实际适配，不可执行交付中不可信的代码。若平台额外字段或正式输出路径不同，必须逐项核对。`--verify-only` 可对外置清单重检已有产物、并以同一可确认字体独立渲染 PNG 防止仅更新其散列即蒙混。

静态 PNG 交付不接受 APNG 多帧：不能用正确首帧替整个文件验证。

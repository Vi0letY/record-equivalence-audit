---
name: academic-ppt-template-guard
description: 使用真实 PowerPoint 母版和版式完成学术 PPT 模板适配，并逐页核对证据、原始嵌入图及导出版本。适用于已有指定模板或指定版式的学术演示，亦可按独立约定检查 PDF 中标题或图注是否换字体，不用于凭参考图虚构母版、改写科研事实或生成无来源图表。
---

# 学术 PPT 真套版与逐页验收

先用 `python3 -B scripts/pptx_guard.py catalog /input/template.pptx` 查看实际模板（按实际路径替换）。确认任务要求的是换版、在底稿上编辑，还是从论文新做。使用 [合同示例](contract.md) 确定独立验收范围。只报告真实做过的检查。

1. **先读本案。** 读取真实 `/input/case.json`、`task.md` 和可用的 `environment/resources.yaml`，再读实际模板、现有底稿与源材料。记录受众、时长、页数、维持原底稿的要求、每个事实或图表的原文定位。不要根据材料名推测内容。涉及来源定位时把原件 SHA-256 与 PDF 物理页或原始文本行号冻结在 `source.witness` 里，优先在合同顶层写 `"require_source_witness":true`。需区分同数字不同组别时可用 `shared_phrases` 同时核对原文限定词和可编辑文本。物理页、PDF 元数据标签和页面实际印字分开。扫描或疑似隐藏文字层用原件彩色裁片复核，OCR 不作为已核验的引文。无法核实的定位须说明，不以文件内命中冒充页码核准。按研究问题、方法、结果、限制梳理讲解顺序；提前列出工单规定的页、图、限制和输出字段，单独保存独立验收合同，不能由做好的 PPT 反推验收答案。
2. **按模板选位。** 在独立验收合同中对必须有内容的文字槽声明 `required_text`，讲稿提示写 `notes_phrases`（格式见 [接口](contract.md)）。只验占位符关系不能说明已填文字，备注页脚也不能替代讲稿正文。 `catalog` 列出版式名称、实际包内路径、母版、主题与占位符。按页角色选版式，不能按版式序号套用。若一个名称在多个母版下重复，使用确认的真实版式路径。写一行能复述的页主张，加讲解备注和证据定位，遵守页数；正文再长也先删冗余，不任意压低字体。
3. **生成可编辑 PPTX。** 先辨别是否必须沿用现有底稿。确需在原稿上编辑时只在副本上改，不能用重造稿冒充。若还明确要求原页序、全部纯文字、备注和原图不变，先执行 `python3 -B scripts/draft_scope.py ORIGINAL.pptx`，在独立合同写入原稿摘要与同页保留要求，再用 `audit` 复核真实成品（见 [工单边界](contract.md)）。切勿在允许改写、重排或需要复杂对象时滥用逐字模式。 对于「从指定模板填文字、插原图」的工单，写 `plan.json`，用 `adapt` 输出新文档。文字保留为可编辑占位符，原 PNG/JPEG 在模板槽内等比嵌入。若要求保留底稿动画、分组图、原生图表/表格或对象编辑，用平台实际可用的工具在副本上修改，再用 `audit` 检查适配结果；不要用 `adapt` 覆盖原件或以整页截图代替。尽早保存完整到手的 PPTX 和真实部分结果，再逐页修补。
4. **以交付文件为准。** 用 `render` 在可用的 Office 渲染器导出 PDF/PNG，再用此前冻结的合同跑 `audit`。核对结果是「幻灯片→版式→母版→主题」真实关系、按页定位的可编辑占位符、科学数字和范围、讲者备注、图件来源和比例。导出检查按页核对文本，且把收据的原 PPTX 与 PDF 哈希绑在一起；如果工具支持并在合同开启，还检查同位置的 PDF 图像像素。逐页打开真实预览补查截字、对齐、字体替换及图例。已有足够定位时，在 fit.json 顶层写 `"ink_check":true`，用完整可见文字行作锚进行局部渲染检查；白字、遮挡、低对比、复杂底图和无法隔离区分处理，不把可抽取文字当看得见。没有渲染器不能把未渲染当通过；打不开、材料缺失、可疑项、手工复核分别记录。
5. **按原工单落盘。** 最终可编辑 PPTX、真实 PDF/PNG、页级证据与变更记录写入 `/app/output`。按真实 `output_contract` 逐项核对字段、嵌套必填项、类型和枚举。脚本只做已声明的检查，不替代原合同。逐页确认主张/图件与来源齐全；不含科学主张的封面或章节页可写明用途，不编引用。一定写 `result.json`、原 `case_id`、实际状态、来源与不确定项；审计 JSON 是额外证据，不代替工单要求。稿件有已确认缺陷时如实标记并优先修复受影响页。

从 Skill 根目录运行 `python3 -B scripts/pptx_guard.py --help`。见 [接口与最小示例](contract.md)。`catalog/adapt/audit` 的 PPTX 部分只用 Python 3.10+ 标准库；核对 PDF 原件需要 pdfinfo 与 pdftotext；不安装依赖或打开网络。渲染使用现场可用的 soffice/LibreOffice 和 Poppler，严格 PDF 图片核对另外可用 PyMuPDF。缺少工具或原图转码时保留能复核的部分结果，不承诺同一版式对所有平台兼容。


## 可选的一次交付入口
当真实工单属于按指定模板填页、原图放进槽位的支持范围，并且原数据、独立验收合同及逐页计划已审核，可以调用：

    python3 -B scripts/deliver.py --case CASE --task TASK --template TEMPLATE --source-root SOURCE_DIR --plan PLAN --contract AUDIT_CONTRACT --output EMPTY_DIR

真实输出里保留可编辑 PPTX、PDF、每页 PNG、结构验收、出处、审计计划和变更记录；图片和文本验收各自按已有工具实测。逐页 PNG 另外从交付的 PDF 重渲染，比较真实像素而非相信回执。它需要 Pillow 和相同的 Poppler 渲染参数。没有工具不能把预览标通过；可选审核出错时保留已有 PPTX、真实渲染和 partial/review 记录；异版本渲染可能像素不同，按现场同源导出后重验。基础 result 会把未能映射的原字段标为 partial，仍要按实际工单逐条核对类型和额外约束，不得拿本地可打开代替正式验收。不能代替真正底稿上的图表、动画、特殊对象或语义编辑；原文件必须保持不变。

## 有明确字号与版面下限时
从原工单和指定模板独立冻结 fit.json：case_id、page_size_pt 及 slots（page、slot、box_pt=[左,顶,右,底]、min_pt、唯一 anchors）。EMU÷12700 为 point，取 PDF 左上，旋转未知不可猜。PyMuPDF 在场时给 deliver.py 加 --typography-contract fit.json，或运行：
    python -B scripts/pdf_text_fit.py --pdf ACTUAL.pdf --contract fit.json --report NEW.json
从真实导出的 PDF 中检查字号和文本块边界。若开启 ink_check，还会记录指定锚点是否在真实 PDF 裁片内产生像素；先看 issues 里的 decision 和具体页、位置。证据绑定当前 PDF；锚点缺失或歧义需要复核。仅查有锚点的文本块，不能证明遮挡、缺字和完整视觉质量，仍需逐页目检。

## 模板或工单指定字体时
1. 生成前，从模板实际槽位和已核验字库/字体规范独立确定 PDF 字体名。给 fit.json 的相应槽增加 `font_policy`，并选覆盖相关文字的唯一锚点；完整流程加 `--typography-contract`，格式及复验命令见 [contract.md](contract.md)。如果没有可靠映射，不从成品反推；保留字体证据并在最终状态写明未核实。
2. 导出后看 `typography-readback.json` 的 `font_audit` 与 result 的 issues / change_log。只对锚点命中的文字片段按约定核对。未批准字体或不确定项需复核；已批准替代仍注明出处。可改用已有合规字体环境重导、重验，不能静默改模板或放宽要求。
3. 在交付前，使用独立冻结的 fit.json、实际 PDF、`--verify-report` 复验记录。另查图片、讲稿、原图页码、页序和科学事实，逐页目检。脚本不证明字体文件身份、替换原因或全册可读性，也不替代实际任务约定。

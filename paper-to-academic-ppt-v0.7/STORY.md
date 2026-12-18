# v0.7 可复跑协议

## 一次真实运行的最小示意

从本包根目录，用两个不存在的新目录：

```sh
python -B examples/synthetic.py /tmp/paper-synthetic-input . /tmp/paper-synthetic-out
```

这是自造的涂层温度实验，不是正式题。样例自带仅用于该实验的固定审读标签，不能用它给新工单做批量审批。脚本生成一个可编辑母版、含图的 PDF 和案例约束，实际调用 inspect 与 build；可看输入目录中的 outline.json、ledger.json（完整字段例）及输出中的 talk.pptx、talk.pdf、逐页 PNG、evidence-map.json、render.json、result.json。示意：5 页，合计 180 秒，图 A 的 42.7 °C 与 36.4 °C 只描述灯下端点；末页不外推到户外。不要把这些值带入别的论文。

## 填写账本

- inspect 在 inventory.json 输出真实文本层、母版和版式 XML 路径、占位符 idx/type/坐标、已有底稿文字、case_id 和四份输入摘要；可选 --skeleton 生成尚未填写的账本。不假定首页就是封面。输入路径变更而内容不变可复跑。
- 保留 case_id、sha256。填写 audience、slide_count、duration_seconds、language、min_pt（字号下限，10–44，按工单；无约束时明示自行设定）。若前三字段不在 case 顶层，constraint_quotes 对应键填 task.md 中含同一值的原文片段，时间可为秒或整数分钟。字段名异构、内容冲突或复杂逻辑另按原题适配，代码不理解自然语言约束。可选 allowed_fonts 填真正允许的 PDF 字体内部名，包括粗体等字形。
- slides 每行 id 唯一；role 依次 question、method、result、limitations，允许连续多页同类，至少各一页；seconds 正整数。title 为按听众改写的标题；fact 为原文中短而完整的一句，保留必要条件；cue 是独立讲者提示。为减少错误，将实测数字写入 fact，不在标题或备注中另造数字。uncertainty 记录适用范围或未知项。所有权、结论和语言需核原文，脚本只用已复核标签，不推测事实。
- locator = {"page":3,"anchor":"After 30","excerpt":"完整原句"}。page 是从 1 开始的物理页；anchor 必须是 excerpt 前缀；excerpt 与 fact 按 NFC 和空白规范化后一致，在本页唯一。owner 为 this_study 或 prior_work；evidence_kind 为 context、procedure、observed 或 limitation。结果必须是经核定的本文 observed；非此次实测的核心主张另写适配，不冒充实测。
- layout 和 layout_xml 从同一个实际版式抄取。title_idx、body_idx 分别选择标题和正文/内容文字占位符。不指定颜色和字号覆盖模板。若是受限底稿，核对每一页的 seed_id 和 seed_text 必须与原件完全一致后才设置 mode；不得改变其他图文、覆盖非空备注或保留未知内容。存在附加元素时停用这一路径。
- 需要单张原图的页另加 figure，例 {"label":"Fig. A.","idx":2,"xyxy_pt":[36,130,336,353],"locator":{"page":3,"anchor":"Fig. A.","excerpt":"Fig. A. Endpoints of the controlled lamp test."}}。坐标从未旋转 PDF 左上角起算，单位点，右下边界贴近图下方图注。图注和主张同页，给出完整图号与本页唯一的整段原图注，裁取整幅含必要单位；idx 是该页独立 OBJECT 或 PICTURE 槽。每页至多一图，从原文 2× 裁取，等比放入槽内；图是独立媒体，不是数据可编辑图表。核对图注对应的确切子图，自动检查位置和像素，不证明语义。
- 单栏横排图注须是紧邻图下方的完整 PDF 文本块。可以连续换行；不可截断、跨栏、仅写图号或跳到同页另一图。结果中 figure.source.caption_lines_pt 记录每行物理坐标。无法绑定时，跳过此图，保留对应页原句、提示与预览，并以 partial、退出码 2 和 review_items 标注待核事项。扫描页无可定位的主张时，连可核对的文字底稿也无法生成，可能为 blocked。多栏、图注与正文粘在同一块、图片背景、缺少可见性标记的旧解析器请手查；不要为通过检查而删掉工单要图的要求。位置、像素与文字吻合，仍不能证明图中数据、子图或归属正确。
- map 只给需要别名的字段，例如 {"main_result":"deck","page_evidence":"sources"}。可用原生值：case_id、status、deck、pdf、previews、evidence_map（路径）、sources（含定位和逐页备注的数组）、notes、render_report、fonts、versions、changes、uncertainty、输入与产物摘要。result 不支持随意嵌套字段重组。支持字段名数组、平面字段字典或本地无引用 JSON Schema properties；不自动解释字段的语义。复杂约束按真实工单另写适配并核验，不删除未知字段来绕过失败。
- 输出目录必须是新目录。挡在组稿前则 blocked，已保存可编辑稿但导出、审计或映射失败为 partial，具体见 error/detail。缺鉴别力的文本层、公式图片和跨栏歧义不能盲信抽取。若依赖缺失而脚本无法启动，Agent 需自行先保存 case_id 和未完成原因。任何状态都要独立检查正式输出路径和文件是否齐备。

## 标题和原生讲稿的独立审读

1. 让未撰稿的读者使用 `review-request` 生成的 JSON、对应原始 PDF（物理页从 1 开始）及工单，不给作者想证明的结论。先读具体原句、邻接条件、同一实验的图注与关键限制，再分别判定整个 title 和 cue；一句话中只要有一项无证，不对整个字段给通过。
2. `reviewer` 写区分角色的简短标签。对每个字段，`verdict` 可填 `supported`（原文支持的具体表述）、`neutral`（不主张结果的导航/提问/讲述动作）、`contradicted`（原文反驳）或 `unresolved`（证据不足，含图文冲突）。`rationale` 点明最重要的对象、归属、边界、否定或因果。若为 `supported`，`locators` 至少一个（最多四个），与账本 locator 相同结构；`neutral` 可为空。可判定的话也要准确保留限制。中性不等于语气温和；“所有条件都适用”即使写得含蓄仍需证据。图线或两处来源不一致时，明确冲突来源，不凭可信度猜一边。
3. 不改 request 的提案、绑定摘要和序号。审读者另存已填 JSON 并独立取该文件 SHA-256。构建时附 `--review` 和 `--review-sha256`；手工修改稿件后重新生成申请及审读相关页，未改页的逐页绑定可保留。改了 PDF、工单或其他全案信息则重新审读全案。不能把作者自己的断言写成独立实验证据。
4. 若审读没到或失败，脚本保留已定位的正文、图和其他页，只把相关标题/讲稿换成显眼的待核提示，结果 `partial`/退出 2；漏数、错引用等原有机械检查仍保留。审读者提供的标签与经定位的原文被绑定到精确字稿，作者需另开真实 PDF 与原生 PPTX 备注确认最终成品。脚本不验证审读者身份，也不会自动证明语义或因果；不要把作者自填标签说成独立审读。

## 可恢复的逐页拒绝

当某页原文定位失败、完整证据句超过 360 字符、归属不符合约定、数字未绑定、或讲稿不合格时，新版不会放行该页。其标题、正文和备注改成明显待核提示，不保留被拒事实、图片或伪来源。保留同一版式及页序，并尽力完成其余页和渲染，结果始终标为 partial/退出 2。result.json 的 review_items 区分 claim 与 figure，列页码和错误类型。修完原句/来源和真图后，从新目录重新完整复验。若工单允许，不用把超长段落塞进幻灯片；优先选足以保留条件的短原句。若没有任何页通过或存在结构、模板、工单等整套问题，仍可能 blocked；不把局部文件当成正式成品。

## 运行环境

实测 Python 3.12.16、Poppler pdftotext 25.03、LibreOfficeDev 26.8 alpha（soffice）、python-pptx 1.0.2、PyMuPDF 1.26.6、Pillow 13.0、lxml 6.1.1、jsonschema 4.26（Schema 时）；示例另用 reportlab 4.4.10、Liberation Sans。优先核对平台预装清单，勿擅自联网或改全局。独立环境可用 python -m pip install python-pptx pymupdf pillow lxml jsonschema reportlab，系统层需安装 LibreOffice Impress、poppler-utils 和模板对应字体。旧比例模式另见 CONTRACT.md。本包不附第三方程序或字体。

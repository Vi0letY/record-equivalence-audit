# 接口与最小示例

## 适用边界

- 输入为带真实母版与命名版式的未加密 Transitional PPTX 或 POTX。采纳模板图设计关系但不搬运旧底稿页面、备注、动画或个人元数据；公开发行前仍应检查源图许可。显式指定审核中的真实模板，不能拿待验收文件同时当模板。
- `adapt` 只填版式中的唯一文本占位符、原 PNG/JPEG 和可编辑备注。不处理新建 native charts、Office OLE、含宏项目、模板外部设计关系、任意版式重排、已截图的文字可编辑化或所有字体/母版特性。对确需保留矢量图/动画/现有页面的任务，使用现场编辑器，脚本只作为审计补充。未测试 PowerPoint 本机和正式隐藏案例。
- 证据合同只验证人工或独立读取原文后明确声明的范围。严格模式优先核对原始 PDF 物理页或原始 UTF-8 文本的行范围（见下文），`locator` 必须能定位原材料；抽取失败时不能制造文本。数字采用规范化后的字面数字顺序，不对舍入、科学单位或推导自行判断；单位、限制用精确短语或另行复核。没有证据不填。文件路径必须相对 `--source-root`。
- 普通图源验证字节一致；转码、裁切、绘制的新图需换成另行验证且有来源记录的交付图，不得借哈希证明事实。严格 PDF 图检验证处于指定页面和位置的图像对象与原解码像素一致；合法转码、颜色空间变化、透明度变化、整页拼合导出或缺依赖时需手工复核。它不替代视觉查漏，也不保证图未被其他形状遮挡。
- PDF 文本抽取有字体/编码边界，少字或异体不一定是断言错误。所有失败先看报告；不要用上一次 PDF、改期望值或临时手写假附件通过。运行所有写入都用新路径，避免把旧稿当本案结果。

## 示例（自造内容，不是正式题目答案）

设模板存在唯一 `Findings` 版式，含 `Title`、`Caption`、`Chart Frame` 真实占位符，输入文件有 `report.txt` 和 `fig2.png`。

`plan.json`：
```json
{"slides":[{"layout":"Findings","text":{"Title":"A组泄漏率下降","Caption":"图2：12.4% 降至 9.1%，仅A组。"},"figures":{"Chart Frame":"fig2.png"},"notes":"图2，结果第3段。仅能说明A组。"}]}
```

从源文件和工单独立取得的 `acceptance.json`：
```json
{
  "case_id":"synthetic-example",
  "slides":[{"layout":"Findings","placeholders":["Title"],"claims":[{
    "slot":"Caption",
    "numbers":["2","12.4%","9.1%"],
    "phrases":["仅A组"],
    "source":{"file":"report.txt","locator":"结果第3段；图2","excerpt":"图2 A组由12.4%降至9.1%。"}
  }],"figures":[{"slot":"Chart Frame","file":"fig2.png","locator":"图2","check_pdf_picture":true}],
  "notes_phrases":["结果第3段"],"render_phrases":["12.4%","9.1%"]}]
}
```

输出文件和渲染父目录须已存在，目标文件和 `preview` 子目录不得先存在。
```sh
python3 -B scripts/pptx_guard.py catalog /input/template.pptx
python3 -B scripts/pptx_guard.py adapt --template /input/template.pptx --source-root /input --plan /app/work/plan.json --output /app/output/talk.pptx
python3 -B scripts/pptx_guard.py render --deck /app/output/talk.pptx --out-dir /app/output/preview --png
python3 -B scripts/pptx_guard.py audit --template /input/template.pptx --source-root /input --deck /app/output/talk.pptx --contract /app/work/acceptance.json --pdf /app/output/preview/talk.pdf --render-receipt /app/output/preview/render_receipt.json --report /app/output/template_evidence.json
```
脚本退出码：0 表示已声明的机器可验项通过或命令成功；2 表示已产出逐页审计且有待复核项；1 表示工具/输入或调用失败。仅生成 PPTX 的情况不传 `--pdf`，保留 `render.status=not_run`。若部署没有 PyMuPDF，不承诺严格图像核验；对需要它的工单，保留说明、PDF 实物和人工核对结果。

## v0.4 可选字体核对：仅限指定锚点

以下为**示例输入**，只在真实工单给出相应约束，且独立核准模板、坐标及 PDF 字体名时使用。不能从待验 PDF 把出现的所有字体抄进白名单。示例沿用上方工单的 Caption，假设模板为 960 × 540 pt。请按真实模板替换坐标及字号；PPTX 的 EMU 除以 12700 得 pt，框从左上角按左、上、右、下标定。

```json
{
  "case_id": "synthetic-example",
  "page_size_pt": [960, 540],
  "slots": [{
    "page": 1, "slot": "Caption",
    "box_pt": [60, 140, 510, 235], "min_pt": 16,
    "anchors": ["12.4%", "9.1%"],
    "font_policy": {
      "requested_family": "Arial",
      "basis": "示例：源模板 Findings 版式 Caption 的拉丁字体约定，示例字体名册第 1 项",
      "primary_pdf_faces": ["ArialMT", "Arial"],
      "approved_substitutions": []
    }
  }]
}
```

- `requested_family` 是模板要求的字族；`basis` 是独立复核依据，`primary_pdf_faces` 是经核准的首选 PDF 字体实际名称（1–32 个、不重复）。按 PyMuPDF span.font 返回值逐字匹配，区分大小写，不猜别名、不做相似度匹配、不接受通配符。人读字族名与实际 PDF 名可能不同。
- 只有明确获准时才填写可选 `approved_substitutions`，例如 `[{"pdf_face":"LiberationSans","approval":"示例：组会版附件 F2 允许此替代"}]`。至多 32 条，不能和首选或其他替代重名。程序不验证许可真伪。每槽只定义一套规则；不同槽可分别定义。没有可靠名称、文字区段需不同规则或证据不确定时请人工复核。
- `anchors` 每项必须在该页唯一，且在同一 PDF 文本块内。字号和边界仍检查命中块；字体**仅检查**与唯一锚点相交的非空文字片段。与旧版相同，查找锚点时归并空白并做 NFKC 规范化，所以字体检查不代表科学符号语义或全文精确匹配。请同时核对原文、上标和单位。重叠锚点不重复计同一片段。未给该槽配 `font_policy` 仍只做原有字框和字号检查，不声称字体符合。
- 不安装字体、不能判断替换发生的确切环节；PDF 不可提取、锚点不明或字体名缺失时需复核。不要自动把未声明的字形或回退作为正确。必要时保留可打开的部分稿，写明哪些页待核实。

按 `SKILL.md` 的 `deliver.py` 命令加 `--typography-contract /app/work/fit.json`，或在已生成的 PDF 上独立生成记录。脚本均从 Skill 根目录执行，不能覆写旧记录。若完整流程已生成 `typography-readback.json`，只运行第二条。

```sh
python3 -B scripts/pdf_text_fit.py --pdf /app/output/render/slides.pdf --contract /app/work/fit.json --report /app/output/typography-readback.json
python3 -B scripts/pdf_text_fit.py --pdf /app/output/render/slides.pdf --contract /app/work/fit.json --verify-report /app/output/typography-readback.json
```

**示意输出**：期望 Arial，实得 LiberationSans，且无批准时，单项记录出现 `{"code":"unapproved_pdf_face","page":1,"slot":"Caption","pdf_face":"LiberationSans"}`（节选），完整交付标记 review；在已审批情况下，`checks[].font_audit.decisions[]` 将列 `approved_substitute` 和依据，完整交付的 `change_log` 记录该页与实用字体。用原始冻结合同复验，独立重算记录，含 PDF、合同摘要及全部判断。返回 `record_matches=true` 仅说明记录可信地反映本次重算；同时需 `status=checks_passed`。缺记录、内容不符、不可读或仍有未解决问题，退出码 2。输入合同无效等错误为非零。换渲染器、字库或解析工具版本应在同一环境重新生成、复核，保留旧件。

本地实测环境：Python 3.12、PyMuPDF 1.26.6、Pillow 13、LibreOfficeDev 26.8、Poppler 26.05。使用平台现场提供的兼容工具，不联网安装；`soffice` 或 `libreoffice`、`pdfinfo`、`pdftotext` 和 `pdftoppm` 通过 PATH 查找，Python 包从当前解释器读取。缺依赖请保留可复核的部分结果，不声称正式运行成功。

## 可编辑正文与讲者备注（v0.5）

在生成前，逐页把必须有可编辑文字的精确槽名写到 slides 中对应页的 `"required_text":["Title","Caption"]`。这也是占位符绑定检查，不能用同名浮动框代替。凡声明了 claims 的槽自动要求可编辑。旧的 placeholders 只要求绑定，图框、留白占位符、日期和页码等动态域不要当作必填纯文字。已有 notes_phrases 仍为该页只有讲者才需要的非空提示，例如 `"notes_phrases":["结果第3段","仅A组"]`。只对真实工单需要的页设置，空数组不检查。

上述字段随原 `audit` 和 `deliver.py` 生效，无需额外命令。检查单页的原生文本形状、非空文字和显式隐藏、禁止编辑或禁止选中标记。备注仅从与该页双向关联的唯一讲者正文中读取，页脚、日期或其他形状里的文字不算。支持拆分文字 run、多段及软换行。动态域、复杂对象及不能确定的输入请单独复核；此检查不代表已在 PowerPoint 点击编辑，也不保证放映时无遮挡。报告中 editable-text 与 speaker-notes 分别记录部件、槽、文本字符数及 UTF-8 文本摘要。举例：第 3 页备注只剩页脚含提示时，发出 `{"slide":3,"code":"notes"}`（示意节选），请在第 3 页真正的“备注”正文中更正，重新导出后再查。

## 保留原稿内容（v0.6，可选）

仅当实际任务**限定页序和内容不变**时使用。先打开原底稿并与研究材料核对，保存原件。运行：

    python3 -B scripts/draft_scope.py /input/prior.pptx

它只读取原件，列出逐页对象名称、类型和内容摘要，不抄录正文。确认字面保留适用后，把来源放入独立合同顶层，例如：

    "draft":{"mode":"same-order-verbatim","file":"prior.pptx","sha256":"<原底稿的64位小写SHA-256>"}

file 相对 --source-root。不能用成品作为原底稿。逐页默认名称相同；如第 2 页名为 Research Question 的原文本框移入新模板的 Title 槽，只在对应页的 slides 记录增加 `"draft_names":{"Research Question":"Title"}`。原名须真实，不能合并到同一槽。新稿各项须绑定到真实模板占位符。原图还要按前述 figures 格式独立列出图源与位置，避免原字节正确却放错地方。

- 按通常流程生成或编辑。需要保留原文件对象时用原生编辑器改副本，再用原 `render`、`audit` 命令核对。只有工单明确允许从模板重建普通文字和原图时才走 `adapt` 或 `deliver.py`。本功能做复验，不自动搬运或重写原稿。
- 在 slide-audit.json 的 draft、pages[].draft_match 中检查原件摘要，以及各页原生可编辑文字、原图字节和备注正文。正文按 Unicode 字面与段序比较，软换行和段落分隔都读成换行；不做单位或标点模糊化。字形风格、项目符号、链接、讲解合理性和放映效果仍要单独检查。示意：若同一标题由“更高”变为“更低”，即使数值和母版都没错，也会报 `{"slide":3,"code":"draft_content"}`（节选）。数字正确不能代替原意。
- 仅支持普通、唯一命名、可见的顶层文本与未裁切嵌入 PNG/JPEG、可读的原生讲者正文、1–100 页。不承诺保留图表、表格、复合对象、动画、注释、动态域、公式、富文本含义或附加版面对象。来源不符或对象超范围时须看具体原因，不得通过删掉源对象、放宽合同或改摘要取巧。保留可开实物，按工单说明部分完成和待复核项。改变页序、浓缩讲稿或重组内容时，改用真实逐页证据映射，不开逐字模式。


## 原文件中的引文位置（v0.7）

先用真实原文核实每个主张，再冻结引用。严格核对建议在独立验收合同顶层写 `"require_source_witness": true`，对每个申报的文字主张在 `source` 写原件相对路径、准确摘录和范围。实物 SHA-256 可由 `python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" FILE` 算出，不能从交付件反推。示例为字段格式，替换摘要与内容：

    {"file":"source.pdf","locator":"pdf-page:1",
     "excerpt":"Repeatability SD: 0.8 mV\nBench R only.",
     "witness":{"sha256":"<原始 PDF 的 64 位小写十六进制摘要>","physical_page":1,
                "shared_phrases":["Bench R only."]}}

PDF 用从 1 起的**物理页**，包括封面，不是页脚印刷编号。保留足以区分人群、条件和单位的上下文。使用现场 Poppler 的 pdfinfo 和 pdftotext -layout，不跨页拼接，只合并空白，大小写、科学符号和标点按原样。无文字层、乱码、提取报错、跨页或重复引文、页码不符均需复核。扫描件与隐形 OCR 层无法靠此证明图面正确，必须对原页人工确认；不能把 OCR 副本或重排文本标作原件。仅核验文字层，不推导结论、不查图像语义或讲者备注引文。原件上限 96 MiB，PDF 最多 2000 页，文本提取上限 16 MiB、每次命令 15 秒；依赖缺失或超限时保留部分结果并写明限制。

若**原始材料本身**是 UTF-8 文本（最多 16 MiB），可用 `"file":"source.txt","locator":"lines:3-5","witness":{"sha256":"<原文 SHA-256>","lines":[3,5]}` 和该范围的 `excerpt`。从 1 起计，包含首尾，首尾行都要实际引用；不能用整篇包住一句话。可选 `shared_phrases` 含 1–24 个不同原样限定词，每个须在摘录和当前可编辑文字中各唯一出现；适合重要组别、单位或条件，翻译转述不用硬配。启用后检查结果中 text-anchor 的 `locator_verified:true`、`verified_range`、源文件和范围文本摘要。旧版自由定位文本不填写 witness 且未开启严格模式时仅校对文件内有无摘录，标记 `locator_verified:false`，不能声称定位已验证。指向 PDF 的引用须换用原件和物理页。脚本只核验已申报范围，仍需逐页检查遗漏、引文语义及图表来源。

## 实渲文字筛查（v0.8，可选）

在独立 fit.json 顶层增加 `"ink_check":true`。优先选择能在 PDF 中稳定落到完整文字片段的唯一锚点，如一行图注。调用仍是 pdf_text_fit.py 或 deliver.py 加 --typography-contract；不改已有参数。不是新建临时伪稿与成品对照：只在内存的当前**真实 PDF 副本**隔离相应可提取文字，保留图像、底色和其他图形，再用同一渲染器比对原、去字裁片。副本不写盘、不交付。报告绑定 PDF、合同、两个片区的像素摘要、页与槽。已有记录可用 --verify-report 重跑。

- `fail / no_visible_ink`：目标文字可抽取，但放映画面中去掉它前后没有像素变化。排查白字、透明或遮挡，不因文本抽取成功而放行。
- `manual_review`：变化太弱、受影响像素太少、去字区底色非近似均匀、锚点只是一个片段的子串、相邻文字重叠、导出特性或工具无法隔离等。按页/槽/坐标打开实际预览，核对指标、图例、单位和限制是否可见；先调整成品，再重导和复验，不能靠缩短锚点或删项过关。
- `no_issue_seen`：该片段在较平坦背景上有可观像素变化，只是初筛，不是逐字可读、对比度标准符合、跨设备或全页无重叠的证明。对指定槽逐页目检。判读参考为实际改变像素的第 95 百分位亮度比 3:1、平坦底背景通道跨度 8（均为本地筛查阈值，不是规范）；最终以真正播放稿是否清楚为准。

启用时需 PyMuPDF 具备仅移除文本、保留矢量图与图片的能力。每轮最多隔离 128 个完整片段、1,600 万采样像素；超限如实复核，不做整册光栅化。若没有依赖或平台不支持，仍保留稳定可开的 PPTX／已取得导出件，记录未核实范围；不得安装工具来冒充已能渲染。没有 ink_check 时既有字号与字体功能不变。

## 扫描原件与印刷页码（v0.8，可选）

三种号码不要混同：`physical_page` 是封面也计算在内的 PDF 物理页，从 1 开始；`pdf_label` 是 PDF /PageLabels 的阅读器标签；`printed_page.text` 是页面上真正印着的字符。下面只示意可加到已有 PDF witness 的字段，按真实工单冻结：

    "pdf_label":"Appendix-89",
    "visual":{"scan_region":[0.05,0.1,0.74,0.42],
              "printed_page":{"text":"Printed page 7","region":[0.06,0.89,0.45,0.98]}}

`visual` 只按原件已知区域选择 scan_region 和/或 printed_page。坐标为 PDF 按显示方向从左上归一化到 [0,1] 的左上右下；扫描区域未知时 [0,0,1,1] 是整页，不能把不清楚的裁片当原文确认。明确声明元数据标签但与对应页不一致，报告 source_label_mismatch；未声明、缺失或重号不推算为印刷页。实物印刷页码有候选文本也须看裁片。可选的隐藏文字层筛检不能识别一切 OCR 页，尤其需按原材料说明主动声明 scan_region。未声明且缺文字层仍视为证据不可核，不能从空文本中造范围。

运行 deliver.py 会在输出的 source-review 子目录保存可生成的原件裁片；手动 audit 可加 --source-review-dir 新目录。还可只读原件，生成一张指定物理页的供复核裁片：

    python3 -B scripts/source_page_review.py ORIGINAL.pdf --physical-page 2 --region 0 0 1 1 --expected-sha256 ORIGINAL_SHA256 --out-dir NEW_DIR

每片记录实物 SHA-256、物理页、坐标与裁片摘要。source_manual_review 不表示摘录或印刷页已证真；OCR、机械抽取、手工输入的预期标签都只能找位置。复核底片上的组别、符号、单位及脚注才决定是否保留主张，并在最终记录注明仍存的分歧。有条件可另取可信、同版有文字层原件独立比对。缺 PyMuPDF 时打开原件或用已有 pdftoppm 按物理页查看，报告当前不能自动出具裁片或验证标签；普通文本原件不需要它。科学符号、上下标和组别用 shared_phrases 裸串逐字核对，不只依赖旧数字抽取。

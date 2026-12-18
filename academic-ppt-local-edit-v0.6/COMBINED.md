# 合并修订：一处数据勘误，图表、正文和讲稿都要改

适用：同一指定页的一个原生单系列簇状柱图、至少一处可编辑正文或图注、至少一段原生讲者备注，共同引用同一项测量，工单要求从旧值更正为新值，页序、对象、单位及其他文字保持不变。只改图表、只改文字仍用原入口，见 [图表接口](CONTRACT.md) 和 [文字接口](TEXT_EDIT.md)。工单需要改多项测量、跨页改、复杂图表、大范围跨 run 改写或新做全稿时，不用这条窄路径冒充整案。Python 3.10+，须已有 lxml，不下载依赖。

## 1. 先冻结工单，不从成品补写

从 Skill 根目录运行：

~~~sh
python3 -B combined_edit.py inspect START.pptx --case CASE.json --task TASK.md
~~~

先读原 case、原任务和勘误材料。另由独立核对者根据真实页码、稳定幻灯片 ID、部件和形状 ID，列出**每一处工单要求的**图表、普通文字、讲者正文。相同数字、标题或段落不能当成对象身份。占位符或许显示同一句话，但讲者正文和页脚不是同一个对象。用 inspect 查询实际连接和原始文本，只核对本案授权的位置，不从待验 PPTX 反推新值。

以下是**合成调用示例**。实际 case、页、ID、文件、单元格和 SHA-256 都须重新核实。SHA-256 用原文件计算，不能用文档中示意的字符串。正文及讲稿每项都保留原值文句和只替换一个数字后的精确文句。数值连同单位在原段只出现一次；只改这一处数字，不改其他字、空格、单位和格式。

~~~json
{
  "schema": "ppt-combined-correction/1",
  "case_id": "synthetic-combined",
  "case_sha256": "<原 case SHA-256>",
  "task_sha256": "<原任务 SHA-256>",
  "source_sha256": "<起始 PPTX SHA-256>",
  "slide": {
    "page": 2, "id": "257",
    "part": "ppt/slides/slide2.xml",
    "notes_part": "ppt/notesSlides/notesSlide2.xml"
  },
  "unit": "MPa",
  "chart": {
    "shape_id": "4", "sheet": "Chart Data", "cell": "B2",
    "category": "Baseline batch", "series": "Flexural strength (MPa)",
    "old": "12.4", "new": "13.7"
  },
  "body": [{
    "shape_id": "3", "paragraph": 1,
    "before": "Baseline measured 12.4 MPa.",
    "after": "Baseline measured 13.7 MPa."
  }],
  "speaker": [{
    "shape_id": "3", "paragraph": 1,
    "before": "Tell the room: the baseline was 12.4 MPa.",
    "after": "Tell the room: the baseline was 13.7 MPa."
  }],
  "evidence": {
    "file": "errata.txt", "sha256": "<原勘误 SHA-256>",
    "mode": "text-lines", "locator": "lines:3-3",
    "excerpt": "Baseline batch: 13.7 MPa is the corrected flexural strength."
  }
}
~~~

- slide.page 与 paragraph 从 1 起，slide.id 和 shape_id 是 OOXML 十进制 ID（字符串），不要填排序序号或把图表形状 ID 当讲稿 ID。保留原模板与其他幻灯片标签、笔记页脚、历史版本，同一个 notes 部件不能被多个页面共享或背向错误页面。
- evidence.file 是 --source-root 下的相对文件。text-lines 模式下，UTF-8 勘误示例第 3 行为上面摘录；入口在起止行（含首尾）内核对摘录恰好出现一次。摘录含与原图对应的确切类别、新值及单位；场景解释仍需要核对者判断。扫描 PDF、Excel 或其他二进制源可用 manual-locator 写实际物理页或表/单元格，提供实际人工核过的摘录。这个分支只核原件摘要，不自动验证摘录或页码，保留待人工复核。不把另造转述当原文件。
- 图表单位需出现在该图的原生系列名、图标题或数值轴标题中；句子中的单位不能替代图自身。数据按受支持的十进制规则；文字的空格、精度和格式以冻结的原段和新段为准。尚不能改多处分开的数字、翻译句子或重排演讲稿。已列范围正确不代表漏列的其他要点已改。
- 将表存成 SCOPE.json 后，核对者用 sha256sum SCOPE.json 或平台上的文件摘要工具独立记录 64 位十六进制摘要。先冻结并核对，再用该摘要审核执行。任何修改先出新表、重新冻结；不得为使成品通过而现算合同或换摘要。

## 2. 在同一明确范围内修订与读回

~~~sh
python3 -B combined_edit.py patch START.pptx --case CASE.json --task TASK.md \
  --source-root INPUT_DIR --scope SCOPE.json --scope-sha256 REVIEWED_SHA256 --out NEW.pptx
python3 -B combined_edit.py audit START.pptx --case CASE.json --task TASK.md \
  --source-root INPUT_DIR --scope SCOPE.json --scope-sha256 REVIEWED_SHA256 --actual NEW.pptx
~~~

输出路径须不存在，且父目录可写并支持安全的同目录硬链接；异常退出 2，不发布中间稿或重写原件。成功输出 JSON：以原稿、规范化图表中间态、与中间态绑定的文字计划、实际最终稿形成摘要链。从实际最终包重新读图表缓存、内嵌工作簿、正文和讲稿，核对指定对象和未授权部件；不依赖 writer 日志。中间态是独立复核所用的规范化 ZIP，不是另一个要上传的 PPTX。审计时没有必要提供作者的中间文件。

**示意输出**：案例 synthetic-combined 的第 2 页有 chart、body、speaker 三类覆盖；13.7 同时出现在图表缓存、内嵌数值、指定正文和原生讲稿。若少列 speaker，或交付稿把讲稿放回 12.4，在图和文字都正确时仍拒绝。历史第 1 页保持 12.4。

## 3. 看实际导出，再交付

把原稿和最终稿用同一现场的 Office 渲染器分别导成 PDF，再按同一分辨率逐页检查 PNG。例如，用 Poppler 的 pdftoppm -png -r 85 把 PDF 转 PNG。在目标页独立核对图号、类别、单位、标签可读性和允许的改动区域。其余页具体比较变化；不要把视觉无差异当成讲稿没串页。脚本不替代视觉检查、讲稿实读和科学事实审查。现场无渲染器或文字、研究叙事、复杂对象不能完成时，按任务保留真实部分结果，写明范围。最终输出仍用真实 case.json 的 output_contract，连同真实导出、来源、变化及不确定性记录；结构报告不是整个工单的结果，也不能代替正式评分。

### 4. 可选的双 PDF 交叉核对

若工单要求原生柱状图显示精确数值标签，且图表标签与待改正文均为单行水平文字，推荐在真实导出后运行。依赖现有 Python、lxml、PyMuPDF（需支持文本专用移除，本地验证 1.26.6）；无依赖时不要安装、不要声称已渲染，按第 3 节人工查验。脚本不会启动 Office、联网或改动 PDF。先在可信环境，把源稿和实际交付稿分别导出到**新的独立目录**，记录渲染器、版本、输入与导出 SHA-256。核对来源，不能拿历史 PDF、截图或自行重排的版本冒充实际导出件。

~~~sh
python3 -B check_export.py START.pptx --actual NEW.pptx --before-pdf START.pdf --after-pdf NEW.pdf \
  --case CASE.json --task TASK.md --source-root INPUT_DIR \
  --scope SCOPE.json --scope-sha256 REVIEWED_SHA256
~~~

- 重新按合同核验原生稿与讲稿，再比较两份 PDF 的页序位置、尺寸、逐页 RGB 摘要。非目标页应无变化；目标页要有变化。对照物理边界和原生坐标轴固定上下限；核对经批准的精确数字是否位于正确类别上方/下方、单位是否在图框内、每条单行正文是否在自己的文本框内。
- v0.6 再检查目标页授权区外是否有任何可见差异。只排除原生图框和前后已匹配的具体正文／图注行，并留 1 像素栅格边界，不排除整页或整个文本框。输出 `target_page_outside_scope` 中的差异像素数及包围框，定位串稿、不相关标题或页脚变化；该检查不比较图框或已匹配文字行内部。同一可信渲染器、字体和配置下分别重导，不能用不同颜色设置或字体替换的 PDF 硬过核验。
- 对两份 PDF 的内存副本只移除文字而保留图形和图片，统计相应字形区域的灰度像素变化。PDF 可提取文字但被同色遮住时，变化可能为零；按 flags、before_after、inconclusive 里的页码、对象、字形框回看原 PDF 和 PNG。此值是局部差异，不是质量分或 OCR；重叠字形、弱对比、复杂背景、代用字体等仍须肉眼看图。
- 退出码 0、bounded_export_checks_pass 表示仅已核对这些项目；3、review 表示冲突或视觉证据不足，如跨行、无精确标签、轴范围不足。2、blocked 表示输入、原生核验、依赖或解析异常。后两者都不得宣称整案已通过。绝不为使读数出现擅自改变作者的单位、轴范围、版式或小数位。工单不要求原图显示精确标签时，按真实合同另审。最大 60 页、单 PDF 60 MB，限可信本地文件。脚本不能凭两个文件证明 PDF 就是由该 PPTX 所导出，也不证明科研事实、讲稿播放或目标页任意版式无误。

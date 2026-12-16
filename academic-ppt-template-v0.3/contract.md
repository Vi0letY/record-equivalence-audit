# 接口与最小示例

## 适用边界

- 输入为带真实母版与命名版式的未加密 Transitional PPTX 或 POTX。采纳模板图设计关系但不搬运旧底稿页面、备注、动画或个人元数据；公开发行前仍应检查源图许可。显式指定审核中的真实模板，不能拿待验收文件同时当模板。
- `adapt` 只填版式中的唯一文本占位符、原 PNG/JPEG 和可编辑备注。不处理新建 native charts、Office OLE、含宏项目、模板外部设计关系、任意版式重排、已截图的文字可编辑化或所有字体/母版特性。对确需保留矢量图/动画/现有页面的任务，使用现场编辑器，脚本只作为审计补充。未测试 PowerPoint 本机和正式隐藏案例。
- 证据合同只验证人工或独立读取原文后明确声明的范围。对照文件须为可读取的 UTF-8 原始材料/从 PDF 逐页抽取并核对的文本，`locator` 必须能定位原材料；抽取失败时不能制造文本。数字采用规范化后的字面数字顺序，不对舍入、科学单位或推导自行判断；单位、限制用精确短语或另行复核。没有证据不填。文件路径必须相对 `--source-root`。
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


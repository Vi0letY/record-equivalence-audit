# 旧版比例差与单图路径（非指定模板入口）

依赖：Python 3.10+、Poppler `pdftotext`、LibreOffice `soffice`、PyMuPDF、Pillow、python-pptx、Noto Sans CJK SC；Linux 可以通过 fontconfig 找到字体文件，Windows 或自选执行环境可显式传 `--font-file` 和 `--soffice`。不自动安装依赖。

```sh
python scripts/deliver.py --paper /input/paper.pdf \
  --cards /review/cards.json --cards-sha256 <独立冻结的SHA256> \
  --draft /work/claim-plan.json --source-root /review \
  --binding /review/figure-binding.json --binding-sha256 <独立冻结的SHA256> \
  --seconds 35 65 90 50 --out /work/new-run
```

- cards 与 draft 使用 `scripts/paper_claims.py` 顶部协议；cards 从论文原文独立提出，draft 只选择证据 ID、已支持的页面角色和窄范围断言。先按原工单冻结，再运行。用新草稿验证，不在验收失败后修改独立金标。
- 单一图绑定字段：`asset_key, panel, pdf_page, pdf_sha256, file, sha256, crop_box_pt, raster_dpi`。路径相对 --source-root，72–300 DPI，MuPDF RGB。坐标为 PDF 物理页点单位，裁框结尾需在核准图注上方 0–35 pt。图经过从原页裁框重渲逐像素对比；PDF 再扫描页面真正绘制的图片，并比较目标区域可见像素。这里的视觉差异门槛仅为损坏/遮挡哨兵，并非每个输出像素与原相同。
- 输出 `result.json` 与独立证据页 `evidence-map.json`；仅 `passed=true` 代表完整工作流成功。失败可能保留草稿和日志，不可作为成功交付。成功追加 `applied-plan.json`、`slides/talk.pptx`、`slides/talk.pdf`、`slides/page-*.png` 与 `slides/readback.json`。
- 学术结论的可信度仍以原文和独立评审卡为准。审计不是论文事实认证，不使用模型推断不存在的证据。脚本按本演示结构保留可编辑文字与备注；原论文图为直接裁取的媒体对象，不声称可编辑数据。

可选人工复核讲稿：传 `--narration narration.json --narration-sha256 <独立核准的SHA256>`，格式 `{"source_sha256":"原PDF的数值","pages":{"1":"第1页讲述正文","2":"第2页讲述正文"}}`，页码键按顺序。讲稿内容的事实与节奏要人工复核；脚本验证的是原样写进 PPTX 可编辑备注，不把讲稿文字当成原文证据。没有讲稿时仅生成讲者提示，不能声称完成了足额讲稿。

## v0.3 科学符号保真

论文文本层、锚点、摘录和显示语句统一采用 Unicode NFC 并折叠连续空白，保留上下标等兼容字符。原文 10³ 不接受平写 103，原文确实为 103 时也不会改成指数。此检查依赖文本层本身保留符号，不从字形位置推断指数，不替代目检。旧卡若曾将符号改成平写，请回原文复核后重新冻结。

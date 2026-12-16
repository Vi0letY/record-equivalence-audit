# 一处原生图表修订的接口

小范围：带内部嵌入 xlsx 的一个原生二维单系列簇状柱图，显示列为 A 的类别和 B 的数值（B1 系列名，A2/B2 起连续）。严格读出 Excel 的书、sheet、简单的缓存引用及原值，不处理公式、复杂区域、共享目标图框、复杂绘图类型、图表样式附件、主控件、嵌入对象、宏、主动外链、签名文件、旋转/嵌套图框、多个工作表。不会联网，不以 LibreOffice 转制或截图代替可编辑原件。使用 Python 3.10+ 标准库，不额外安装依赖。

    python -B chart_patch.py inspect --source ORIGINAL.pptx
    python -B chart_patch.py patch --source ORIGINAL.pptx --order REVIEWED.json --output NEW.pptx
    python -B chart_patch.py audit --source ORIGINAL.pptx --order REVIEWED.json --output NEW.pptx

patch 会先做独立读回检查才写新文件。任何已有输出都不会覆盖。audit 只读原/新稿，不调用候选生成器，不信任自产改动清单。标准输出 JSON；退出码 0 仅指当前支持范围内的检查通过，2 表示异常。

## REVIEWED.json

    {
      "source_sha256": "<已冻结的实际起始稿 SHA-256>",
      "slide_id": "257",
      "shape_id": "4",
      "sheet": "Chart Data",
      "cell": "B2",
      "category": "Baseline batch",
      "series": "Flexural strength (MPa)",
      "old": "12.4",
      "new": "13.7"
    }

这里的 IDs 和测量是假设示例，不可照搬正式工单。依照独立原记录核定目标和单位，数值写十进制字符串。inspect 可查真正的对象 ID，不能以页面序号替代 slide_id。操作只有一个原生图表的一个数值，不改所有同时引用它的历史快照。若真实任务要求所有引用同步更新，不适用于此补丁。

## 技术验收与留档

- 按 OOXML 关系从实际幻灯片查原生图表再查嵌入 xlsx，不以 ZIP 文件名、图表标题或作者声称的变更判定。目标页仅重指向隔离图表，相邻页仍用原关系。
- 列出的缓存值、类别和 Excel 单元格必须一致。保存前后读取实际压缩包，原 PPTX 不改。保持非许可部件字节相同，另读回新克隆除了规定数值及其依赖重指向没有其他变更。未见股价/统计模块等，不声称验证研究结论，更不声称验证复杂模板或 PPT 自动生成。
- 用环境提供的同一 Office 渲染器在独立配置下分别导出原/改稿。独立比对非目标页和尺寸，在目标页检查具体标签及获准图框。Office 导出即使看似正确也不能盖过工作簿/图表缓存不一致。保留不同版本和 SHA-256，不以 PDF 元数据差异当成版式变化。

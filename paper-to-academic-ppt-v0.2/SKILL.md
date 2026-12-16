---
name: paper-talk-evidence
description: Turn a text-layer paper into a traceable editable academic talk using independent evidence cards, actual source panels, and per-slide Office render readback. Use when the work order values claim fidelity, scope conditions, and editable deliverables.
---

# 论文转学术 PPT：先核对证据，再渲染演示稿

1. 读完整工单并登记听众、时长、语言、页数、版式和交付物。逐页阅读论文正文及图注，不以摘要代替原文；引文页码用 PDF 物理页，印刷页码可另记。没有文本层或图证不清时，不假造 OCR、文字或图像。
2. 把题面、高风险论断、限定条件和原文摘录交给独立复核者，生成并冻结 evidence cards（格式见脚本及 CONTRACT.md）。同文数字出现在多处时，用相邻图注和研究条件定位。精确绑定原 PDF 和评审卡 SHA-256，不能用演示稿倒填证据。数值比较要给原始分子分母、效应与单位，不把百分点写成相对变化。
3. 独立拟定四种角色的简洁结构：问题、方法、实测结果、局限。给每页明确时长和备注，按真实工单指定顺序和数目。不无证据地补充显著性、机制、因果或外推。冻结的是证据，不是每页排版；演示稿不得释放未通过的论断。
4. 需要原图时由复核者标定原文图和相邻图注、物理页和裁框，原始裁片必须是无损 RGB。图旁或备注标出来源。此版本只支持一个经核准的图绑定和「图注就在原图下面」的裁切约定。不同布局需先人工复核、另选适用实现，不能改图号来过门槛。
5. 用 `scripts/deliver.py` 在新目录重跑原文检验、生成可编辑 PPTX、独立 Office 渲染为 PDF 和页图，读回可编辑文字、讲者备注、PDF 实际文本位置和字号、嵌入图和真正可见像素。只交付已通过的演示稿；真实演示时另作计时彩排，分配的秒数不是计时测得。
6. 最后只报告实际生成并验证的材料。外部发表、平台提交、正式轨迹和账号操作不属于本 Skill。

## 已验边界

使用英文、带正常文本层的 4 页自造论文验证。PDF 证据由 Poppler 检查，PPTX 用 python-pptx 构建，LibreOffice 渲染，PyMuPDF 与 Pillow 检查图和 PDF。没有运行官方隐藏案例、评测、A/B 或 Microsoft PowerPoint 本机；不承诺 PDF 生成可替代本机字符/字体检查。对动效、非简易图、外部模板、复杂语言混排或特殊字形，应补工单所需专项验证。

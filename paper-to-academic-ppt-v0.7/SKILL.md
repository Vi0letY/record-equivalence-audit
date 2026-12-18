---
name: paper-talk-evidence
description: Turn a text-layer research paper into an editable academic talk in supplied native PPTX layouts. Use when the case needs a timed narrative, claim-to-page and figure citations, speaker notes, a verified Office export and case-bound results. Not a general template restyler.
---

# 论文转学术 PPT · v0.7

先读 /input/case.json、task.md、environment/resources.yaml（按实际位置）及原始材料。确认听众的知识起点、问题、时间、页数、语言、必须引用的图表、输出文件名、软件/字体及是否必须保留底稿。不要拿文件名、摘要、示例或领域标签当原文；有冲突就保留可用部分并明确标记。只操作当前工单文件，不上传、不提交、不改全局配置。

## 先形成可复核的内容，再写页

1. 一眼判断路径。实际标题/正文占位符版式 + 文本层 PDF，先运行下方 inspect。若是空模板，使用真实母版新建各页。若是同页数且仅含待填文字占位符的底稿，须工单允许逐页替换，核原值后在账本写 mode=replace_placeholders。不能直接删已有页或新建默认空白 PPT 冒充模板。
2. 读完原文和图注。先列问题、方法、主要实测、限制，再选一条能让该听众作判断的主线。每页只突出一个主张：由标题讲含义、短原句给条件和数值、备注讲口头强调与下一页的关系。开头引出待决问题，末页明确不能推出什么。不要把示意图、文献回顾或模拟写成实测，不把相关写成因果，不擅加显著性。
3. 在工作区填写 outline.json，另存 ledger.json。独立回查高风险页的物理页码、图号、样本、单位、负号、上下标、实验条件和归属；条件被剪掉时换完整句，不要只留下漂亮的数。图只能从本次论文裁取。逐页时间合计必须符合工单，备注不照抄页面。详见 STORY.md。先把大纲和证据表作为可恢复中间件保存；复核后冻结 SHA-256，改动事实或版式必须重新复核。
4. 用 review-request 导出逐页标题与讲稿待核表。另找一位未参与撰写的审读者（有独立 Agent 则用它，否则人工），直接看原文和图，不沿用作者的归因。区分导航与事实，尤其检查看似合理的范围扩大、否定、归属或因果改写。审读后运行 build；无法取得独立审读时仅生成待核草稿。主动打开每张预览核对可读性、遮挡、语言、页脚和图文对应，重新读回 result.json 对照原工单逐字段核验，不将程序的 ok 说成科学结论经认证。过长则重写标题/换有足够空间的版式/换等义完整证据，禁缩字过线。重跑用新目录。留足时间交付，不要在一种版式上用完整轮预算。

## 执行（按工单改路径）

```sh
S=/skills/weekly-skill
cd /app/work
python -B "$S/scripts/story.py" inspect --case /input/case.json --task /input/task.md --paper /input/paper.pdf --template /input/template.pptx --out inventory.json --skeleton outline.json
# 无顶层 slide_count 且无等页底稿时，inspect 另加 --count 工单页数；按 STORY.md 填表并独立复核。
sha256sum ledger.json
python -B "$S/scripts/story.py" review-request --case /input/case.json --task /input/task.md --paper /input/paper.pdf --template /input/template.pptx --ledger ledger.json --ledger-sha256 已核准的摘要 --out wording-request.json
# 审读者逐字段填写，另存 wording-reviewed.json 并给出 SHA-256；不要把空表当成已复核。
python -B "$S/scripts/story.py" build --case /input/case.json --task /input/task.md --paper /input/paper.pdf --template /input/template.pptx --ledger ledger.json --ledger-sha256 已核准的摘要 --review wording-reviewed.json --review-sha256 审读表摘要 --out run01
```

将本轮真实产物及 result.json 按原工单放入 /app/output，保留 case_id、所有 output_contract 原字段、来源、版本、状态、不确定性和变更。需要改名时同步改引用与校验值。明确区分缺材料、无法判断和运行失败；失败要保存可核查的部分和具体缺口，不能谎称成功。不要将演示样例、官方轨迹或预制答案放进正式输出。

图号不能单独认图。填写经核对的整段原图注，再把原文、子图、坐标轴、单位和数据方向与成品逐一比对。发现 review_items 时，该页的图已暂扣，保留草稿，按 STORY.md 查明原因再交付。

标题与讲稿独立复核未完成或原文不支持时，仅替换这一页的对应字段，保留可核实的原句、图片和其他页；partial/退出 2 不能当作完成。审读口径及格式见 STORY.md。

逐页原文复核失败时，输出中可能保留其余已核页面和明确的「待核」原位占页。检查 review_items，不能把 partial/退出 2 的草稿列为完成。

## 不匹配就换方法

- 特殊模板、指定封面或附录超出四角色结构、散文式/无文本层材料、跨页大表、翻译、任意图注或既有丰富媒体：遵循题面，用现有工具逐页改原件副本，自己写同样的页级证据和备注，渲染验证后按实际状态交付；未验证项写明，不伪装走过脚本。勿凭样例猜题。
- 仅在不要求外部模板且是两组比例差、单图的情形，可用 CONTRACT.md 旧入口做分母和百分点重算；其 result.json 是局部报告，另按实际工单汇总，不能替代正式结构。

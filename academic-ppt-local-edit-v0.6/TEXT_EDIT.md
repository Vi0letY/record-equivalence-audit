# 可编辑正文和原生讲稿的限定修订
输入可以是有现成文字型图注、普通可编辑段落或演讲备注的 PPTX。用 lxml，无安装步骤或外网调用；在环境已提供该依赖时使用。只改原生图表走既有 chart_patch.py；同页同一勘误还需同步图表、正文和讲稿时，走 [组合入口](COMBINED.md)。SmartArt、分组形状、自动域、列表构建、换行、复杂对象及跨多个装饰 run 的大重写不属于这一条路线。
1. `python3 -B text_scope_patch.py inspect START.pptx` 获取原稿 SHA、真实 slide_id、shape_id、段列表与讲稿正文。演讲稿仅正文，不以备注页脚替代。
2. 从真实工单独立填写 order.json。示意结构（编号和原文只是示例）：
```json
{"case_id":"原工单 ID","original_sha256":"inspect 读取的原稿摘要","edits":[{"slide_id":257,"part":"slide","shape_id":2,"paragraph":1,"before":"Run N=12 units","after":"Run N=18 units","source":"勘误第4行"},{"slide_id":257,"part":"notes","paragraph":1,"before":"Recorded 12 units.","after":"Recorded 18 units.","source":"勘误第5行"}]}
```
3. `python3 -B text_scope_patch.py patch START.pptx --order order.json --out NEW.pptx`。从未改动的起始文件重新运行 `python3 -B text_scope_patch.py audit START.pptx --order order.json --actual NEW.pptx`。它核对全部 PPTX 部件、封存原文、真实备注与授权范围；事务里的任何条目不符合，不写本轮整体编辑。纯文字同格式段可直接改，或唯一格式 run 内局改。禁止用图像覆盖普通文字。
4. 用同一现场渲染器导出旧、增订版的每一页，检查非目标页相同，目标页内容未截断，保留实际 PDF/PNG、日志和来源；若无真实导出器只交已产可编辑文件、部分结果和具体限制。结构审计不证明版面正常。最终按原任务全字段映射，不把脚本状态直接写成已完成正式工单。

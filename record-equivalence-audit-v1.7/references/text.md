# 从文字工单定位条款

适用于 UTF-8 的正文、TXT 或 Markdown。先把工单和字典读完，确认哪个条款决定本次版本、哪些字段在该版本有效。规则用原件里的稳定字词定位每一条，脚本每次都从原件取值。不要从例子猜测字典，也不要先把答案抄成一份自制的“原件”。

## 最小示例

对照 [工单](../examples/order.txt)、[版本字典](../examples/revisions.md)、[表](../examples/films.csv) 和 [完整配置](../examples/films.json)。从 Skill 根目录执行以下命令。

```sh
python -X utf8 -B scripts/batch.py inspect --table examples/films.csv examples/films.json --dictionary examples/revisions.md --order examples/order.txt
python -X utf8 -B scripts/batch.py run report --case-id film --table examples/films.csv examples/films.json --dictionary examples/revisions.md --order examples/order.txt
python -X utf8 -B scripts/batch.py verify report --case-id film --table examples/films.csv examples/films.json --dictionary examples/revisions.md --order examples/order.txt
```

## 配置写法

在规则对象加入 `text_bindings`，不与 JSON 的 bindings 同时用。

- **有版次**时，`select` 在 --order 指定的工单里取版名。例如 `{"before":"本次采用《","after":"》。"}`。标题按 heading 前缀（默认 `"## "`）、版名、heading_end 后缀（默认空）逐字拼成。只有标题完全一致且唯一才继续。取标题后至下一个相同前缀标题或行首 Markdown 标题之前的行。方括号标题可以用 `"heading":"[","heading_end":"]"`。版名必须来自工单。若工单与字典是同一个文件，可将同一路径同时传入两个参数。
- **无版次且全文只有一套口径**时用 `"flat":true`，不传 --order。不能借此绕过版本冲突。
- **fields** 是字段名到定位对象的映射。before 必填，默认从行首匹配。after 默认取至行尾，给出时须匹配行尾。句子中间取值才设 `"inline":true`，例如从同一行分别取数值列和单位列。每个定位只准命中一行，界限字符串也只能出现一次，提取内容去最外侧空白。只用原文固定字词作界限，不把本批版名、主键分量或换算系数写进界限。不要截掉否定词、例外说明或作用域。
- **标量**支持 value、unit、fixed_unit、target。**列表**支持 key、numeric_missing、protected 和 factors。用 sep 指明实际分隔符，无 sep 按单项读取。例如键以中文顿号分隔时用 `"sep":"、"`。不自动剥除标点、反引号或引号。若编码包含有意义的首尾空格，应手工设置精确文本规则。
- **factors** 要与 target 一起绑定。每一项是 `数值 单位 = 数值 单位`，目标单位恰在一侧。自动加上目标到自身的乘数 1。两侧顺序均可。只支持直接正比例关系，单位名不含空白。没有可靠等式时按原文手动配置乘数和出处，不擅自补关系。矛盾等式、非有限十进制乘数、重复定位或未找到章节时保留全表待确认。
- 支持部分绑定。不能用上述方式直接取出的 normalize、key_missing、rounding 等仍在配置顶层填写并给出依据。绑定值与顶层同名值矛盾时拒绝运行。不要把会随换版改变的字段静态固定下来。换版后重新核对手工部分。

## 复核

核对 inspect 的 bindings.selection、version、heading_line 和 fields。每条的 line 从 1 开始，quote 是原行，extracted 是取到的片段。manual 列出未直接绑定的配置键。只对允许留存的文字使用本功能，输出会带所选原行。每表 schema.json 与总结果 sources 均留存定位、文件名及 SHA-256。核验必须传入当批原件。

无法唯一取值时，TEXT_UNRESOLVED 保留所有原行，不比较、不换算。选版指令重复时在 selection.candidates 中列出所有命中行及原文，标题重复时查 heading_candidates，具体字段重复时查 fields 下对应字段的 candidates。没有命中时列表为空。定位边界异常的原行不带 extracted。无需把整份工单加入报告。

检查 issues 和 unresolved，不能仅根据进程退出码认定任务已完成。若属配置错误，按原文修正后重跑。若确为原件冲突，原样报告待确认。语句不规则、跨行、含多重例外时，先核对全文，再按 [手工规则](rules.md) 引用原件行号和限制。脚本验证文本定位和指定关系，无法裁决条款是否具有优先权。

# 科研记录等价性审查 · v1.3

## 好任务

同一样品的浓度可以写成 0.8 mg/L 或 800 μg/L。按整行文本查重会漏掉这对记录。只按样品编号保留首行又会掩盖冲突，甚至误删其他时间的测量。还有一种更隐蔽的错误：新旧列同时存在时，用过期字典也能复跑出完全一致的错误结果。

本作品依据工单明确指定的主键、字典版本与单位关系，逐组给出判断。复核者可以从一条冲突记录回查同组原值、换算乘数、必要时的舍入区间，以及对应的字典条款。

## 好作品

从 [SKILL.md](SKILL.md) 调用。按实际材料准备一张单指标表和 [规则文件](references/rules.md)，用十进制乘数统一单位，再按联合主键比较。只有已明确的舍入规则才用于区间分析。未授权的主键变换、单位猜测和容差均不执行。保留原始列和所有记录，不删行、不填补、不改写源文件。

结构化字典按 [JSON 路径](references/bindings.md) 读取。句式稳定的文字字典可按 [文字定位规则](references/text.md) 从原工单选择章节，记录命中行号、原文、提取值和文件指纹。选版指令冲突时附上候选行，将受影响的表保留待确认。遇到复杂例外或跨行条款，Agent 需查阅原文并逐条注明手工转写依据。

### 最小调用示例

依赖 Python 3.10 或更高版本，仅使用标准库，建议在空闲的目录名下输出。以下命令从 Skill 根目录运行，可将 python 换成本机的 python3。

```sh
python -X utf8 -B scripts/batch.py inspect --table examples/six.csv examples/rules.json
python -B scripts/audit.py examples/six.csv examples/rules.json demo-six --case-id demo-six
python -B scripts/audit.py examples/rounding.csv examples/rounding.json demo-round --case-id demo-round
python -B scripts/batch.py run demo-batch --case-id demo --table examples/six.csv examples/rules.json --table examples/rounding.csv examples/rounding.json --value-field concentration
python -B scripts/batch.py verify demo-batch --case-id demo --table examples/six.csv examples/rules.json --table examples/rounding.csv examples/rounding.json --value-field concentration
python -B -m unittest discover -s scripts -v
```

[六行输入](examples/six.csv) 的示例工单规定样品编号与时间联合唯一。编号去首尾空格后转大写，时间按原文。示例字典规定浓度以 mg/L 为目标，μg/L 乘以 0.001，NT、ND、-999 作为特殊标记。请根据真实材料重新制定规则，不要搬用样例含义。

示例输出应在 rows.csv 中保留原值，并可从 groups.json 按组回查。

| 行号 | 统一值（mg/L） | 分组 | 判断 |
|---|---:|---|---|
| 1、2 | 0.8、0.8 | G01 | 等价重复 |
| 3、4 | 1.2、0.12 | G02 | 数值冲突 |
| 5 | 1.5 | G03 | 无重复，时间不同 |
| 6 | 3 | G04 | 无重复，未判定浓度有效性 |

[舍入示例](examples/rounding.csv) 的导出规则明确规定四舍五入。1.20 mg/L 与 1204 μg/L 换算后的可能区间分别是 [1.195, 1.205) 和 [1.2035, 1.2045)。两者有交集，记录数值却不同，故保留两行待确认。

## 好效果

### 换版时能否发现原有规则已经失效

[5 行合成表](examples/films.csv) 同时保留了两版列。[工单](examples/order.txt) 要求用乙版，[旧版与新版](examples/revisions.md) 对唯一键、单位与缺失码的定义均不同。两条流程都通过了各自的复算。以下为本地可复现示例。

| 方法 | 状态正确 | 状态、换算值、组成员同时正确 |
|---|---:|---:|
| 固定沿用甲版配置 | 2/5 | 0/5 |
| 从本批工单定位乙版 | 5/5 | 5/5 |

第 1、2 行均为 250 nm，第 3 行是另一位置的 300 nm，第 4、5 行为缺失码的两种写法。可运行 `python -B scripts/test_revision_gain.py` 核对。此实验只衡量沿用旧规则的风险。

### 同一任务的独立方案对照

合成质量表有 8 行。基础组自行编写脚本，Skill 组使用定位配置和辅助脚本。保留两组程序后，分别对原工单、切换版名、冲突指令三种输入重放。两组均通过 24 次逐行核对，涵盖状态、换算值、分组、原文和行序。这里重复使用同一张表。开发版原生输出在指令冲突时缺少行号，临时辅助脚本附上全文。定版后使用同一定位配置直接运行，能仅列出两条冲突指令，仍通过全部核对。

Windows、Python 3.12.10 下对首批做本地脚本计时，各预热一次再交替运行 9 次。基础程序中位数约 67 ms，定版 Skill 原生命令约 97 ms。两者产物不同，后者另有原文快照、分组表和配置证据。此计时包含进程启动，未计入 Agent 编写、推理和独立验证时间。这次不主张速度或准确率优势。

### 其他检查

同一个键下的 1 mg 与 1 g 如果被套用整列 mg，会误判成等价。v1.2 在换算前检查表头和字段角色，遇到固定单位与疑似逐行单位并存时标为待确认。已有 JSON 字典时可按 [字段路径](references/bindings.md) 直接读取主键、数值列、单位和乘数。原字典与手工配置矛盾时停止并指出字段，避免反复用同一错误配置复算。可用 `python -B scripts/test_schema.py` 重现这些场景及无绑定时的局限。

六行演示中，逐字比较原始整行找不到相同行。只按规范化后的样品编号保留首行会丢掉第 4 行冲突证据和第 5 行独立时间点。按本方法应得到 4 个主键组，识别 1 个等价组和 1 个冲突组，6 行全部保留。第 6 行的范围有效性不在本次重复审查范围。

跨批复用时，单列文本保留码无法覆盖数值缺失码的新写法。v1.1 将两者分开，按字典要求在换算前做十进制比较。批次报告根据当次记录生成，验证命令从指定输入重新计算，核对报告和各表证据。可用以下命令单独复现换批和错误交付检查。

```sh
python -B scripts/test_batch.py BatchTests.test_two_batches_one_rule BatchTests.test_delivery_stale_or_corrupted
```

上述数据均来自本地合成实验。正式案例、平台增益与评分未知。

### 自查和限制

按 [规则说明](references/rules.md) 核对输入快照、配置、结果行数与分组明细。输入解析或配置错误时查阅错误提示，修正后改用新输出目录。保留每次配置和运行版本，并在变更后复跑自测。当前版本只审查明确可比的单指标与比例换算。若需要改变测量基准、推断单位或裁决冲突真值，应保留数据并交由有依据的流程处理。

维护时在 [作品仓库](https://github.com/Vi0letY/record-equivalence-audit) 记录版本及复现方式。反馈仅使用脱敏的最小示例，勿公开原始研究资料。

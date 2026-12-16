# 科研记录等价性审查 · v1.7（交付列语义验收）

## 好任务

同一样品的浓度可以写成 0.8 mg/L 或 800 μg/L。按整行文本查重会漏掉这对记录。只按样品编号保留首行又会掩盖冲突，甚至误删其他时间的测量。还有一种更隐蔽的错误：新旧列同时存在时，用过期字典也能复跑出完全一致的错误结果。

本作品依据工单明确指定的主键、字典版本与单位关系，逐组给出判断。复核者可以从一条冲突记录回查同组原值、换算乘数、必要时的舍入区间，以及对应的字典条款。

## 好作品

从 [SKILL.md](SKILL.md) 调用。按实际材料准备一张单指标表和 [规则文件](references/rules.md)，用十进制乘数统一单位，再按联合主键比较。只有已明确的舍入规则才用于区间分析。未授权的主键变换、单位猜测和容差均不执行。保留原始列和所有记录，不删行、不填补、不改写源文件。

结构化字典按 [JSON 路径](references/bindings.md) 读取。句式稳定的文字字典可按 [文字定位规则](references/text.md) 从原工单选择章节，记录命中行号、原文、提取值和文件指纹。选版指令冲突时附上候选行，将受影响的表保留待确认。遇到复杂例外或跨行条款，Agent 需查阅原文并逐条注明手工转写依据。

### 当前版：把已核对的结果交成工单要的格式

核心清洗代码与 v1.6 完全相同；追加独立交付列语义检查，防止正确的中间结果被错误映射成最终表。多指标先按工单与生效字典编写规则，执行 aggregate 的 inspect、run、verify，再核对正式交付，不得把该阶段运行成功当作全案成功。工单指定额外表头、列序、分隔符或状态标签时，[交付映射](references/delivery-table.md) 只从已复算的实际记录生成文件，不补行、不重算。投影文件复算之后，仍须按原工单检查全字段、证据和异常；各案的结构以其原始 output_contract 为准。

下面是合成示例（并非正式案例），只使用 Python 3.10+ 标准库。由 Skill 根目录执行，demo-audit 必须尚不存在，required.tsv 也不应已存在：

```sh
python -B scripts/aggregate.py inspect examples/aggregate.csv examples/aggregate.json --case examples/case.json
python -B scripts/aggregate.py run examples/aggregate.csv examples/aggregate.json demo-audit --case examples/case.json
python -B scripts/aggregate.py verify examples/aggregate.csv examples/aggregate.json demo-audit --case examples/case.json
python -B scripts/delivery_table.py export demo-audit/result.json examples/delivery_map.json required.tsv
python -B scripts/delivery_table.py verify demo-audit/result.json examples/delivery_map.json required.tsv
python -B scripts/contract.py examples/case.json demo-audit/result.json
```

合成 TSV 的列依序为原行、指标、标识、规范值和状态；保留全部 12 条，其中第 1 行原始记录换算后为 1000 mg。各行状态和证据由这次真实运行产生，详见 result.json；不得拿示例输出替换官方原件。失败、材料缺失和无法判断须区分，部分产物不得标记全案成功。

### v1.7：复算通过以后，正式表也要验证列语义

旧投影验证会用同一份映射重做，故把 1 g 的原值写进已经改单位为 mg 的规范列时，可自洽地得到 1 mg。本版从独立工单语义规格和已通过核心复算的本次结果出发，在最终 TSV 上按原行与指标检查实际值、原值、两类单位和状态。合成例中，旧 verify 对错误的 1 mg 通过；新门禁拒绝。另拦错单位、缺失充 0、错行替换、对调值、抹前导零、精度写法错误、错状态和错行序。正确表 12 行通过。此处是本地对照，不是正式案例得分。

见 [最终列语义检查](references/semantic-delivery.md)。门禁目前适用于保留原行和指标两个定位列的单个 CSV/TSV；不适用的列或无法唯一对齐的文件要另行复核，不擅自改官方输出。

### v1.5：独立覆盖验收

[独立工单覆盖检查](references/coverage.md) 先从原工单、生效版本及原表确定应交指标与记录，再核对运行配置和交付明细。它检查复算和结构校验不能发现的整指标漏配及同数量错行，并保留原字段定位。运行环境与 v1.4 相同，清洗内核未改。

本地历史盲测材料 GL72 上，完整的 48 条通过；刻意漏配硬度的 38 条产物被独立检查拦住。另测试了记录总数仍是 48 时以重复行替代缺失行、改写来源字段。这里只证实防漏项，不宣称官方加分或效率提升。可随包运行合成示例；不包含本地 GL72 测试输入、历史产物或官方案例答案。

### 多指标汇总表示例

以 [合成工单](examples/case.json)、[12 行长表](examples/aggregate.csv) 和 [分指标规则](examples/aggregate.json) 为例。质量以 mg 计，合成字典允许 0 到 1000 mg，含两端。计数只允许非负整数，-999 为数值缺失码。两类指标分别按 id 分组。所有阈值仅用于演示。

```sh
python -B scripts/aggregate.py inspect examples/aggregate.csv examples/aggregate.json --case examples/case.json
python -B scripts/aggregate.py run examples/aggregate.csv examples/aggregate.json demo-metrics --case examples/case.json
python -B scripts/aggregate.py verify examples/aggregate.csv examples/aggregate.json demo-metrics --case examples/case.json --delivery demo-metrics/result.json
```

示例结果为 2 条等价、2 条冲突、6 条待确认、2 条无重复。第 1、3 行的 1 g 与 1000 mg 等价。第 2 行的计数 1 属于另一指标。第 4、5 行虽然都可换算到 99000 mg，但超出本例允许范围，保留候选值并暂停判断。第 6 行的零原样保留，同组第 7 行非整数，整组待确认。第 8 行缺失码不换算。第 9、10 行为 10 和 20 mg，构成冲突。第 11 行指标未声明，第 12 行是真值零且键唯一。详见 [宽表、编码及交付核对](references/aggregate.md)。

### 单指标最小调用示例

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

### 一个计量错误如何变成假重复

合成反例中的六行包含三对记录。第一对编号相同但指标不同，第二对同为超限质量，第三对主键含替换字符。若把同编号同数值直接认作重复，三对都会被误收。v1.4 按工单分区后，第一对分别为各指标唯一记录，其余四条待确认，全部保留。用 `python -B -m unittest discover -s scripts -p test_aggregate.py -v` 复现。这个反例检验误用单指标规则的风险，不代表平台上的模型增益。下文的独立对照与计时取自 v1.3 阶段，不代表 v1.4 的速度。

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

按 [规则说明](references/rules.md) 核对输入快照、配置、结果行数与分组明细。输入解析或配置错误时查阅错误提示，修正后改用新输出目录。保留每次配置和运行版本，并在变更后复跑自测。每组只比较同指标、同口径的值，单位仅支持比例换算。若需要改变测量基准、推断单位或裁决冲突真值，应保留数据并交由有依据的流程处理。

公开仓库曾保留更早版本，不能用旧链接证明这个候选已经公开或领取附加分。反馈仅使用脱敏的最小示例，勿公开原始研究资料。

### v1.5.1 本地新工单验证

新合成工单 CW27 的裸跑和使用 Skill 流程均为 22/22，未观察到 Agent 准确率增益；处理组只执行流程，未调用 Python 脚本。独立脚本对照发现早版验收未区分明确排除与未知长表代码。新版严格模式可定位未知代码及原行，不把明确排除项混进去。该证据不能外推到官方评分。

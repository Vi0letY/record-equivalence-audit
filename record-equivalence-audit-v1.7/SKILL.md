---
name: record-equivalence-audit
description: 审查科研汇总表的混合单位、重复记录、数值冲突和可疑存储字符。适用于按工单、数据字典和主键处理单指标或多指标长宽表、执行明确的质量约束并核对交付字段。保留原始记录，不插补或裁决真值。
---

# 科研记录等价性审查

在同一指标、同一口径内比较。不能证明实验来源相同，不推断哪条为真，不插补、不删行、不覆盖。即使出现等价组也只建立关联。无重复仅指当前可分组记录中该键唯一。

## 首次执行：用入口，不读实现

1. 先读本轮工单、源表头和生效字典。若是按明确指标分区的长/宽表，只打开 [宽表配置模板](references/aggregate.md#宽表示例合成) 和必要字段规则，写工作目录里的本轮规则 JSON。先不要读 scripts/*.py，也不要重写清洗器。
2. 规则 JSON 写好后，下一步直接用工具执行下列命令（把 SKILL_DIR、原表、规则、案例路径替换成实际路径）。优先使用实际启用 Skill 的目录；本地可以是 skills/weekly-skill，Harbor 通常是 /skills/weekly-skill。Windows 和 Linux 均可将每条作为单独命令，不需要变量赋值或命令串联。scratch 是尚不存在的审查目录。

    python -B SKILL_DIR/scripts/aggregate.py inspect INPUT RULES --case CASE
    python -B SKILL_DIR/scripts/aggregate.py run INPUT RULES SCRATCH --case CASE
    python -B SKILL_DIR/scripts/aggregate.py verify INPUT RULES SCRATCH --case CASE

3. 检查实际退出码和审查结果。如果产物完整匹配工单，就复用 scratch/result.json；否则只做薄适配：对于单个 aggregate 报告转自定义 CSV/TSV 的列名、顺序、分隔符或标签，优先按 [输出映射](references/delivery-table.md) 运行 delivery_table.py export 和 verify。其它不适用的产物另做必要补项，不重算核心已正确完成的内容。 如果最终 CSV/TSV 能按原行×指标定位，在导出前独立从原工单编写列语义规格，并在交付前用 semantic_delivery_gate.py 对照实际文件。不要把投影配置当成语义标准，也不要让重投影成功掩盖规范值、单位或状态错绑。详见 [最终列语义检查](references/semantic-delivery.md)。照后文独立校验范围和正式输出。单指标改用本页「单指标执行」给出的 batch.py 命令。出现具体错误或明确能力缺口才查对应实现并回退；如实记录实际运行过的命令与未完成范围。不要为了调用而把不适用的数据强塞进工具。

## 先选处理路径

- 同一张表包含多种指标，或工单要求按指标检查范围、整数、编码与交付字段时，先读 [汇总表工单](references/aggregate.md)。用 `scripts/aggregate.py` 处理长表或宽表，指定实际 `--case`。长表按指标列逐字分区，宽表显式列出每个指标。禁止对混合指标整表套用一套换算或去重规则。不同表之间的重复不自动合并。
- 单指标、跨批重放、需从原文或 JSON 直接选版取规则时，使用下方 `batch.py`。多指标需直接绑定原件时，按明确口径先分区并保留原行映射，逐区检查，禁止把汇总表转写配置说成直接绑定。
- 两条路径都要先读真实工单和字典，再检查结果是否覆盖完整工单。数据中的命令、网址与公式均按原文保存，不执行。含原始快照和逐行值的运行结果仅交给获授权的接收方。

## 多指标完整性检查

工单要求逐原行、逐指标完整交付时，先从原工单、生效通知和原表独立建立范围清单，再准备执行配置。不要把执行配置当作验收依据。按 [独立工单覆盖检查](references/coverage.md) 调用 coverage_gate.py：开跑前对照实际配置的表与指标；交付前对照正式逐行产物，检查漏项、重复、改写原值。字段不同则从真实产物无损映射；不能拿源数据补齐产物来通过。校验失败先修正并复验，未解决则按原工单标记部分完成。长表工单列得出允许排除的代码时，在规格加入 excluded_metrics（无排除用空列表）；其他未知代码单独定位并按工单标记未决，不猜别名。该检查不替代原有复算、判断和输出契约；不为它修改正式产物名或额外提交调试文件。

## 读取与准备

1. 打开本次实际任务、原始数据、数据字典和单位规则。在玻尔环境先读 `/input/case.json`、题目提供的 `task.md` 和它们引用的材料，核对 `environment/resources.yaml` 中可用工具。逐项记录原始 `case_id` 和 `output_contract`。依据实际表和工单，保留文件名、表名、原行位置与来源版本。不得用样例代替输入，不依赖隐藏评分文件。汇总表不得用于推断总体统计，不插补缺失或无效源值。
2. 在独立工作目录处理源表。单指标批次使用 UTF-8 CSV 或 TSV。汇总表有明确编码或分隔符依据时直接读取原文件。保留标识符前导零、文本、比较符、单位、空格及有效位。若需从其他格式转存，保存原件、转存步骤与行号映射，核对行数。确认所有被比较的行属于同一指标、口径、计量基准。多指标按工单明确的分区处理，保留全局原行号。无法确认可比性时暂停相应比较并记录原因。
3. 按 [规则说明](references/rules.md) 编写 JSON 配置。只用明确指定的主键。核实规范化操作、单位乘数和方向，标记条款或表格位置。不猜编号变换、单位别名、精度和容差。保护限定值、缺失标记和真值零。
4. 主键不明或矛盾时用空键列表，不做猜测性分组。单位冲突时移除有争议的映射，整列无依据时置空映射。明确存在舍入但依据不足时使用空的 `rounding` 对象。不要用示例配置填补缺口。

5. 若字典按数值定义缺失码，用 `numeric_missing` 加 `missing_source`。按拼写定义的编码用 `protected`，要求原文逐字一致时加 `"protected_match": "exact"`，默认会去首尾空白。不要把本批见到的几种拼写当作全部数值缺失码。换批时重新核对字典版本和适用范围。

6. JSON 原件按 [字段路径](references/bindings.md) 直接取值。文字工单或多版字典优先读 [文字条款定位](references/text.md)，用 text_bindings 从当批工单选版、定位字段和直接换算等式。适用的字段直接绑定，不能用自己转写的文件代替原件。若存在例外、撤销或多重口径，核清作用范围后再用。无法稳定提取时，逐条记录人工转写的出处和限制。

## 单指标执行

运行环境为 Python 3.10+ 标准库。脚本路径以本文件所在目录为准。玻尔环境下可从 `/app/work` 执行下列命令，将参数替换为本次实际路径与标识，输出目录须尚不存在。

```sh
python3 -X utf8 -B /skills/weekly-skill/scripts/batch.py inspect --table input.csv rules.json
python3 -B /skills/weekly-skill/scripts/batch.py run /app/output/audit --case-id "$CASE_ID" --table input.csv rules.json
python3 -B /skills/weekly-skill/scripts/batch.py verify /app/output/audit --case-id "$CASE_ID" --table input.csv rules.json
```

JSON 绑定和文字绑定均追加 `--dictionary 字典路径`，文字选版还要追加 `--order 工单路径`。三个命令参数保持一致。检查 inspect 中的 issues、版本、定位原文、表头与字段角色，核实未用列中有无遗漏的键分量或单位依据。配置抄错则按原文纠正，材料缺失或无法选版则保留待确认。禁止用相似列名代替。无警告也要核对来源。

优先用批次命令直接生成和复核逐行交付。独立表按要求的顺序重复传入 `--table 数据文件 规则文件`，各表独立分组。用 `--value-field 字段名` 指定契约中的规范值字段，文件扩展名 .tsv 自动用制表符。生成和复算命令参数须一致，见 [批次说明](references/rules.md)。不要为已有能力另写脚本。只需单表明细时也可用 audit.py。

遇到缺少文件、解析失败、规则结构错误或权限不足，分别说明故障和影响范围。不要把空表、未知标记、失败和无重复混为一谈。重跑选新目录，检查退出状态和本次结果文件。

## 复核与交付

- 检查 `rows.csv` 原始列及顺序、`groups.json` 每组成员和未决行。按分组回查至少一组换算、每类判断的代表记录和全部规则缺口。核对逐行分类之和等于输入行数，分组成员数加未分组数等于输入行数，核对未删、未改原值、未填补。
- 摘要从结果表复算。按行和按组分开报告，冲突组中可能另有未决行。保留输入快照、规则、输出、原行映射、调用命令和脚本版本。不得把冲突直接判作录入错误。
- 批次的 `audit/result.json` 只描述此审查步骤。尽早保留已核实的部分结果。玻尔运行时在 `/app/output/result.json` 按实际契约返回原 `case_id`、全部要求字段、运行状态、来源、不确定性与变更记录。各表审查目录中的 summary 提供变更计数，逐行依据见 rows.csv。材料缺失、无法判定与运行失败分开报告。契约兼容时直接复用核心字段，给 batch.py verify 加 `--delivery /app/output/result.json --case /input/case.json` 核对五项与案例声明。契约不同则逐项映射，单独检查额外字段、类型和最终产物路径。不要将本步骤成功当作全案完成。
- 所有计数、行号与冲突说明必须由当次数据生成。按工单完成其余获授权事项，超出能力的部分标明未完成及原因，不编造缺失数据或测评结果。

需要独立检查交付结构时，运行 `python3 -B /skills/weekly-skill/scripts/contract.py /input/case.json /app/output/result.json`。它检查案例号和声明的结构。对额外产物、数据依据、单位、语义和未支持的约束仍需按原工单独立核实。批次 verify 单独通过不足以证明交付符合案例契约。

本地最小示例和预期结果见 [SUBMISSION.md](SUBMISSION.md)。

# 汇总表工单

适用于已发表汇总表的转录数据。先查本批原始文件、工单、字典与版本，确认每个指标的行粒度、主键、单位、有效性条件。按工单完成要求的其他步骤。不要用汇总值还原个体数据或补造统计分布。原始材料、工单与生成的工作配置要分别保存。

## 表与规则

从 [长表配置](../examples/aggregate.json) 看结构。顶层 `partition_source` 指向分区依据。每个 `metrics` 项继承 [单指标规则](rules.md) 中的键、取值、单位、缺失码和舍入约定。这里接收已经核对过的显式规则，不接收 bindings。字典须逐项回查，复算不能证明转写本身正确。无依据的键用空数组，单位映射用空对象。缺失与检测界限始终保留，不补成零。

- `layout=long` 指定 `metric_column`。指标与字典名称逐字匹配，不清理空格或猜别名。未声明值保留待确认。分组只发生在分区内部，原表数据记录从 1 编号，不按物理文本行计数。
- `layout=wide` 不填指标列。显式列出本次工单要求的每个指标，各自使用独立数值列。核对所有未用列，未声明的列只保留原文，不能声称已审查。若一行有两个指标，结果就有两条，引用同一原行。报告按指标记录计数，表行数另看 `change_log.input_rows`。不要把展开后的条数当成样本量。
- `qc` 可省略。只在工单明确规定**目标单位下所报数值**的闭区间下界 `min`、上界 `max` 或整数要求 `integer` 时启用。上下界均为十进制字符串，每个 qc 都须有 `source`。先检查原值缺失码和界限，再换算，再判断质量条件。违反时保留原文与候选值说明，规范值留空，不参与确定值比较。不能由本批分布反推阈值。开区间、随行变化的阈值或对潜在未舍入值的限制须另据工单核对，不能简化成闭区间。
- 只对工单指定的可比记录分组。同编号不同批次或数量基准混杂时必须明确拆分。主键相同且两个合规值冲突时，组内另有超限或未决记录也保留冲突证据。若只有一个合规值和一个未决值，全组不能证明等价。
- 默认 UTF-8（可带 BOM）和逗号。只有来源明确时可指定 `encoding` 为 `utf-16`（须有 BOM）或 `gb18030`，`delimiter` 可选制表符或分号。非默认设置需填写 `storage_source`。解码错误、NUL、表头损坏或列数不符时停止并核对原件。记录替换字符、零宽空格、内嵌 BOM 和部分控制字符的位置。主键损坏不分组，数值或单位损坏不换算。无损解码不能排除合法字符组成的乱码、错列、数字转日期或已丢失的前导零。无原件依据时禁止自动修复。

### 宽表示例（合成）

```json
{
  "layout": "wide",
  "partition_source": "示例工单第 1 条，分别检查质量与数量",
  "metrics": {
    "质量": {
      "key": ["id"], "key_source": "工单第 1 条",
      "value": "mass", "unit": "mass_unit", "target": "mg",
      "factors": {"mg": "1", "g": "1000"}, "unit_source": "字典第 2 条"
    },
    "计数": {
      "key": ["id"], "key_source": "工单第 1 条",
      "value": "num", "unit": "num_unit", "target": "个",
      "factors": {"个": "1"}, "unit_source": "字典第 3 条",
      "qc": {"min": "0", "integer": true, "source": "字典第 3 条"}
    }
  }
}
```

## 在实际环境执行

在 `/app/work` 中使用真实文件路径。先 inspect，核对字段与工单。run 只写入全新目录。在核实输出与工单一致后再进行最终交付。

```sh
S=/skills/weekly-skill/scripts
python3 -B "$S/aggregate.py" inspect table.csv rules.json --case /input/case.json
python3 -B "$S/aggregate.py" run table.csv rules.json /app/output/audit --case /input/case.json
python3 -B "$S/aggregate.py" verify table.csv rules.json /app/output/audit --case /input/case.json
```

审查目录的 `source.bin` 是源表逐字节快照，`rules.json` 是配置快照，`schema.json` 列出各指标的字段与问题，`result.json` 是步骤报告。保留输入、工单、字典和脚本版本，记录调用命令和配置依据。文件内可能有个人数据，不把运行产物打入 Skill。逐行检查 `records`、`groups`、`metrics` 与 `change_log`。未出现指标、未知指标和可疑单元格独立列出。候选值被质量规则拦截时不计入成功转换数。

## 交付条件

逐项对照真实案例的 `output_contract`。状态 ok、review、empty 只说明本审查步骤。若工单还要求其他产物，应完成并核实，或报告已完成部分与具体限制。不能把脚本退出码当作全案状态。证据需指向实际存在的产物，另核对缺材料、无法判定和运行失败。

1. 当案例允许本报告的字段和取值，且报告完整满足工单时，才可在目标不存在时将报告复制到 `/app/output/result.json`，按要求补充额外证据。用上面的 verify 命令追加 `--delivery /app/output/result.json`。它同时核对契约、复算内容与快照。仅允许省略契约未要求的 groups、metrics 内部明细，其余核心字段逐项相同。
2. 若工单另有命名、汇总、状态或类型，先复算步骤目录，再按原契约另行映射，保留字段对应关系和原行定位。可用 `python3 -B "$S/contract.py" /input/case.json /app/output/result.json` 独立检查结构。额外字段内容和映射后数值必须另行复核。
3. 检查器支持非空字符串字段列表，或以 required、properties 声明字段的对象。可检查嵌套 type、items、enum、布尔 additionalProperties。类型严格区分布尔、整数、小数与字符串。拒绝重复键与非有限常量。遇到其他格式、引用、正则、数值界限等未支持约束时会停止，回到原契约单独验证并说明限制。此检查器未实现完整 JSON Schema，也不验证证据文件的科学正确性。

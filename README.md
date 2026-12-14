# 科研记录等价性审查

给科研汇总表做一次有依据的重复与冲突检查。输入 CSV 或 TSV、数据字典与工单，输出保留全部原值的审查表、逐组判断和可复算的依据。

**版本 1.3**　·　Python 3.10+　·　仅标准库　·　本地离线运行

[Agent 入口](SKILL.md) · [使用方法与实测结果](SUBMISSION.md) · [字段配置](references/rules.md) · [JSON 字典](references/bindings.md) · [文字工单](references/text.md)

## 三个判断例子

| 同一主键下的记录 | 处理 |
|---|---|
| 0.8 mg/L 与 800 μg/L | 按字典换算后一致，标记等价重复，原行都保留 |
| 1.2 mg/L 与 120 μg/L | 严格比较时数值冲突，交由原始资料裁决 |
| 1.20 mg/L 与 1204 μg/L | 若明确分别按 0.01 mg/L 和 1 μg/L 四舍五入，两区间重叠，保留待确认 |

## 运行文字字典示例

在仓库根目录执行。输出目录 demo 必须尚不存在。若本机命令是 python3，请替换 python。

```sh
python -X utf8 -B scripts/batch.py run demo --case-id film --table examples/films.csv examples/films.json --dictionary examples/revisions.md --order examples/order.txt
python -X utf8 -B scripts/batch.py verify demo --case-id film --table examples/films.csv examples/films.json --dictionary examples/revisions.md --order examples/order.txt
```

[示例表](examples/films.csv) 同时含有新旧字段。[工单](examples/order.txt) 选择乙版。打开 `demo/result.json` 查看 5 行结论，打开 `demo/table-01/schema.json` 核对实际读取的版名、行号和原文。第 1、2 行为同一位置的 250 nm，第 3 行来自另一位置，第 4、5 行都命中缺失码。

## 验证与边界

```sh
python -B -m unittest discover -s scripts -v
python -B scripts/test_revision_gain.py
```

仅按明确规则处理可比的单指标记录，支持正比例换算。主键和单位不明时保留待确认。不会自动修正数量级、裁定实验真值、推断总体或插补缺失值。文字定位适用于版次和句式明确的材料。自行配置的路径和条款需要核实。

所有示例均为合成数据。运行产物包含原表快照和引用的条款，请保留在自己的工作目录。请勿把未脱敏数据、凭据或真实受限材料提交到此仓库。

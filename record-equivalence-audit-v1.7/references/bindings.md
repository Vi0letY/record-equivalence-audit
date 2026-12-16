# 对照实际数据字典和表头

当原始 JSON 中已有明确的字段定义时，配置可直接按路径取值。每次执行重新读取原件。用一份字典处理多表时，每份配置可以选取不同节点。若原件为文字或其他结构，保留手动配置并核对原件。

例如，原始字典约定下列主键和计量单位。

```json
{"areas":[{"id":["tile","day"],"measure":"area","units":"u","target":"cm2","scale":{"cm2":1,"mm2":0.01}}]}
```

对应配置只写路径。路径数组中的字符串按对象键精确查找，整数表示数组下标，从 0 开始。

```json
{
  "bindings": {
    "key": ["areas",0,"id"],
    "value": ["areas",0,"measure"],
    "unit": ["areas",0,"units"],
    "target": ["areas",0,"target"],
    "factors": ["areas",0,"scale"]
  }
}
```

```sh
python -X utf8 -B scripts/batch.py inspect --table sheet.csv rules.json --dictionary dictionary.json
python -B scripts/batch.py run output --case-id example --table sheet.csv rules.json --dictionary dictionary.json
python -B scripts/batch.py verify output --case-id example --table sheet.csv rules.json --dictionary dictionary.json
```

- 支持上例五项以及 fixed_unit、normalize、key_missing、numeric_missing、protected、protected_match、rounding。取出的数据结构须与 [规则](rules.md) 对应。factors 和 numeric_missing 可直接读取 JSON 数字，保留十进制精度。单位乘数必须直接表示原单位到目标单位的乘数，不能把分母、换算说明或带偏移量的公式当作乘数。
- 绑定 key、factors、numeric_missing 时，未填相应来源的会记录原件名与路径。其他必要的来源仍需填写。路径不存在、显式绑定与手写字段不一致时停止并指出错误。不要通过删掉正确的原件绑定来绕过矛盾。
- inspect 输出当前表头、使用和未使用列、绑定路径及 issues，发现可保留的未决情况时退出码仍为 0。run 在每张表目录写出 schema.json。若有绑定，还保存原配置 config.json、实际生效的 rules.json 及原件摘要。请另保留字典原件。verify 也需提供同一字典。
- 表头缺主键列或主键与数值列重叠时保留所有记录，暂不分组。缺数值或单位列时不产生换算值。缺步长列仍可报告换算值。按字段问题生成待确认理由，不从其他列补值。
- 使用 fixed_unit 时，如存在常见单位列名（unit、units、u、单位、计量单位、测量单位、量纲，以及以 _unit、_units、单位 结尾的列名，忽略大小写和外围空白），预防性暂停换算。若字典确认该列属于另一指标，才可在配置用 `"unrelated_units":{"mass_unit":"字典 §4，此列属于质量，当前审查面积"}` 逐列说明。若确为本指标的逐行单位，应使用 unit。列名提示不能证明单位含义，也不能识别所有自定义列名。
- 绑定只验证指定路径，无从判定路径是否指错了另一指标。手写配置中真实存在但选错的列、未写入的键分量以及方向写反的乘数，可能通过复算。请保留实际任务说明，检查每项映射。

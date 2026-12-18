# 显式连线与素材版本｜v0.6

用于清楚标注的流程图：每张图有一个主方向，允许不同图取不同方向、无连接的独立对象、分叉、汇入和并列支路。连接可以倾斜，但沿主方向严格前进。不能把回路、跨越线、箭头带条件的复杂流程或必须保留原始折线路由的图，擅自换成此布局。

## 先锁原图和批准件

1. 从实际案例和参考图逐图登记原图定位、画布、主方向、节点 ID、每行文字（注意大小写、符号和单位）、中心锚点、边的起止 ID。对照原图再数一次各角色的逐图份数和系列总份数，独立填写 counts、series_counts，不用错误的绘图输出倒推。不同原图可有不同节点数量和方向。
2. 逐角色确认可否改绘。需要统一画法时，按 SKILL.md 用实际模型，以原对象和参考样式生成/编辑，逐一核对外形、含义、配色、透明边界和额外文字。保留工具真实来源和获批版本，遵守不得改动的文字、单位及科学编码。以同一批参考和相近取景尺度生成；每个可复用对象只生成一次，不给每张图重画。批准图标的 PNG 只在执行环境使用，不提交到文本包。图标没有真来源、模型不可用或无法鉴别时写不确定项，不自行替代。
3. STYLE.json、APPROVED.json、asset_roles 和 nodes 按 INPUTS.md。当前路径需要偶数 icon。先核对工单指定样式和字体可用性，再冻结文件。SHA-256 对文件原始字节计算，不能以重新格式化的 JSON 猜值。asset_pins 是从独立核准件得到的 PNG 摘要，避免重算登记表后悄悄替换对象。
4. 下方只示意结构，替换所有占位内容。每图最多 32 节点、96 条显式边，最多 24 图，画布各维 240–2000 px。lr 为左到右，rl 右到左，tb 顶到底，bt 底到顶。角色名用短拉丁字母数字和 - 或 _，首字符为字母。1–2 行短标签。需要 preview 才导出 PNG。边数组不允许重复或顺序带歧义：每条是 [起点,终点]，绝不根据节点数组顺序添边。

```json
{
  "profile":"g01-graph-v1", "series_id":"<跨版本不变的系列标识>", "case_id":"<工单原 ID>",
  "case_sha256":"<case.json>", "task_sha256":"<task.md>", "style_sha256":"<STYLE.json>", "approved_sha256":"<APPROVED.json>",
  "asset_roles":{"a":{"asset_id":"icon-A","source_ref":"<原对象定位>"},"b":{"asset_id":"icon-B","source_ref":"<另一对象定位>"}},
  "asset_pins":{"a":"<icon-A PNG 哈希>","b":"<icon-B PNG 哈希>"},
  "series_counts":{"a":1,"b":2},
  "figures":[{
    "id":"F","title":"<原题名>","orientation":"tb","canvas":[800,620],"source_ref":"<原图定位>","preview":true,
    "counts":{"a":1,"b":2},"edges":[["n1","n2"],["n1","n3"]],
    "nodes":[
      {"id":"n1","role":"a","anchor":[400,175],"lines":["原标签"],"source_ref":"原图定位1"},
      {"id":"n2","role":"b","anchor":[200,460],"lines":["另一标签"],"source_ref":"原图定位2"},
      {"id":"n3","role":"b","anchor":[600,460],"lines":["第三标签"],"source_ref":"原图定位3"}
    ]
  }]
}
```

若原始 case.json 有能直接对齐的字段，增加 case_bindings，例如 {"/panels/0/title":"/figures/0/title","/panels/0/connections":"/figures/0/edges","/panels/0/labels/1":"/figures/0/nodes/1/lines"}，左为真实案例 JSON 指针，右为锁表指针，逐项按类型和值比对。目标限于原图事实或素材角色。原工单只通过图像给出信息时，必须逐图目检转录，不臆造源字段。顶层 object_counts 和 output_contract.figure_ids 若存在也会核对。

## 运行和核验

依赖 Python 3.10+、Pillow、Inkscape（包括 --query-all）；JSON Schema 的 properties 模式另需 jsonschema。先查环境，不自动安装。实测 Python 3.12、Pillow 13.0、Inkscape 1.4。当前工作目录为新建的 /app/work 子目录：

```sh
S=/skills/weekly-skill
sha256sum /input/case.json /input/task.md STYLE.json APPROVED.json
# 复核后冻结 LOCK.json，锁表和输入在交付目录之外
sha256sum LOCK.json
python -B "$S/series_graph.py" build --case /input/case.json --task /input/task.md --assets APPROVED.json --style STYLE.json --lock LOCK.json --lock-sha256 已核定的实际摘要 --out series
python -B "$S/series_graph.py" verify --case /input/case.json --task /input/task.md --assets APPROVED.json --style STYLE.json --lock LOCK.json --lock-sha256 已核定的实际摘要 --out series
```

先把完成的 series/ 原样核验，再把内容按原工单放入 /app/output。输出包括原生 SVG、所需的同名 PNG、series-map.json、series-style.json、对象及可直接复用的 objects/approved.json、result.json。新一轮可以把上次的 objects/approved.json 用作 --assets，先确认仍在工单允许范围内，再把新登记表摘要写入本轮锁。跨图复用的是 PNG 原件，SVG 标签和边可编辑，图标内部不是矢量。不同角色如实际使用同一对象，应归为同一获准对象，不复制一份换名。

result 默认字段为 case_id、status、run_status、source、figures（按图 ID 索引的实物映射）、style（配置本身）、mapping、style_file、asset_directory、changes、object_counts、uncertainty。若实际 output_contract.required 或 required_fields 有语义等价的附加字段，可用锁表 aliases 指定，例如 {"asset_map":"mapping"}。若原工单以原生 JSON Schema 的 properties 明确列出 case_id 和字段，并规定 additionalProperties: false，则成功时 result.json 只发已声明的字段，对实际结果做原 schema 验证；CLI 报告、series-map.json 等各自保留，不能把它们塞进 result。此路径不自动展开 patternProperties、引用或新的字段语义，也不因隐藏失败状态而通过。未支持的字段必须按工单补齐并验证，不能用占位值冒充成功。嵌套类型、文件重命名或原题要求不同目录结构时，核对每一条相对引用。脚本拒绝时保存可用草稿，在 /app/output/result.json 记录原 case_id、失败原因、可用部分和未完成项，不视作合格产物。

本路径的标题/首行标签、使用到的次行标签或箭头若与不透明底纸为完全相同的 RGB，图面会不可见，报告 INVISIBLE_LAYER，不擅自改工单色值。相近颜色、字形覆盖、模型来源、科学语义、审美和跨工具一致性仍需目检原件与实际成图。

## 继续上一版

冻结上一版 series-map.json 的摘要并核对其归属；本版锁表增加 change，两条命令都加 --previous 上版输出目录。只能选择一种变更。

- 新增或指定替换：{"parent_sha256":"上版映射原件摘要","add":["C"],"replace":["B"]}。未声明的图必须保持 SVG 字节和 PNG 像素不变；不得删旧图。已有角色批准件不漂移。替换部分必须实际改变，不能只换名字。
- 全组样式换版：{"parent_sha256":"上版映射原件摘要","style_keys":["version","title","ink","accent"]}。逐项核对批准的变动字段；不得同时修改科学结构、标签、连线、锚点、原图标题或对象字节。只有原工单允许时改变样式，绝不改变承载科学含义的色码。若所有图不都受所改规则影响，先人工核对具体作用范围，不冒称系列全改成功。

每轮看箭头是否分得清、标签和原图数值是否一致，对难辨或不支持的原图保留原件并按工单使用局部编辑。校验过的摘要仅指该批输入与指定渲染器，并非独立事实认证。


### 新成员需要从未用过的对象

不用预先把未来可能用的所有图标塞进每一套图。先看工单有没有明确指定首次加入的新角色；库里有文件不等于允许使用。核实原图及参考图以后，按 SKILL.md 的素材步骤，仅处理新对象。把上版 objects/ 复制到新的工作目录，原文件不覆盖。在副本里加入新 PNG，并在 approved.json 中追加对应登记（格式见 INPUTS.md）。原角色的 asset_id、version、source_ref、provenance、PNG 摘要都不能变。更新本版锁表的 asset_roles、asset_pins、approved_sha256、各图与系列 counts、节点与显式边。

例如原 case.json 在 /approved_additions/filter 明确列了 {"role":"filter","asset_id":"cartridge-A","approved":true,"figure_ids":["C"]}。C 使用新角色时在锁表写：

    "change":{"parent_sha256":"上版映射文件实测值","add":["C"],
              "new_roles":{"filter":{"case_pointer":"/approved_additions/filter"}}}

替换旧图时把 add 换成 replace，并引用该图实际获批的工单位置。case_pointer 是原案例内的 JSON 指针，不是锁表指针；不修改原工单来凑格式。授权项要有 role、asset_id 与明确的 approved 或 allowed 布尔真值；如另有 version、source_ref、sha256 和 figure_ids，逐项核对。工单中的额外限制也要独立检查。

仅有纯文字授权时，在没有相冲突的结构化来源且逐字核实肯定授权后，才可用 {"task_quote":"原 task.md 中明确同时指明该角色代号与素材 ID 的唯一原句","approval_reviewed":true} 代替 case_pointer 对象。这里不允许把素材列表、否定句或推断当授权。脚本只定位原句、校验标识并记录引文哈希，不能判定自由文本含义；必须人工或 Agent 先审语义和范围。不能确认时保留草稿并注明待核实，不自动按成功交付。

新角色必须与声明相符、至少使用一次且只出现在本轮声明的新增或替换图中；不得将已有图标改名、重编码并冒充新角色。两轮命令都传 --previous。完成后复核 series-map.json → change.introduced 的授权定位、实际图号和节点，未改图的 SVG 与 PNG 差异，及 objects/approved.json 内所有版本。下一版沿用这份新登记及原 PNG，不重复登记 new_roles。全组改变样式仍需单独一轮；角色新增不能和样式变化混用。若必须替换已有图标、合并或撤销角色，此自动路径不支持，保留原件并单独审查，不通过重置系列逃避核对。

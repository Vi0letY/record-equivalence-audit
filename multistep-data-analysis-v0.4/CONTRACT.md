# v0.4 可执行合同

依赖 Python 3.10+ 标准库和 SQLite 3.37+（table_list、trusted_schema）。建立待交付工作目录前不联网也不安装。读取文件应为普通文件；CSV 用 UTF-8，可带 BOM；SQLite 用普通封存本地表，带 WAL、SHM 或 journal 时要求可复查的封存快照，不擅自忽略。源最多 64 MB、10,000 行、16 个明确标记组。

## 冻结计划

从真实工单单独确认后填：

- case_id、case_sha256、task_sha256：原工单 ID，以及 case/task 文件原字节 SHA-256。source 声明 format 为 csv 或 sqlite、sha256、provenance；sqlite 还声明普通表 table。SQL 只查询冻结的明确字段；CSV 读取明确表头，不能凭列序猜。
- columns 提供 row（唯一源行定位）、sample（用于去重的样品实体）、group、value 的真实列名。行与样品键可同列，值和分组列不同。行键需要稳定且唯一，样品键必须是明确类型/身份；两者支持 ASCII 数字或标识，不自动把 01 与 1 合并，键不明确不得自编。台账保留原测量与实际存储类型。CSV 的键一律是文本；SQLite TEXT 与 INTEGER 按注册的原类型及写法甄别。
- metric.label 和 metric.unit：已审核的名称与单位，或注明原资料未声明。groups 为对象数组，每项 storage=text/integer、raw 为精确值字符串、label 是唯一可读标签、include 决定是否纳入。未列入的实际组会阻断发布，不静默漏组。只有字典确定时才能主动排除明列组。
- clean：missing_text 是严格匹配的字符串数组，missing_numeric 按精确数值比较（例如 -888.000 等价 -888），先于有效区间。null_policy=missing/review；invalid_policy=exclude/review，按工单许可将无效文本排除或待查。valid_range、review_range 是十进制字符串的闭区间或 null，表示不设阈值。有效范围之外排除，复核范围之外但仍有效的数值保留并标记。没有规则证据不能想当然设区间，或从数据自动决定本轮统计口径。
- clean.duplicate=identical_keep_first 或 reject。前者只允许同一样品、同组、同一精确数值且均已被纳入的记录折叠，保留字典序最小的 row，重复行仍记录原值和被保留行；样品冲突、缺失/无效重复等停在清洗阶段，不按均值或行序选择。分析只接受 analysis.method=group_descriptive，clean.basis、analysis.basis 需有真实依据。
- source.real_policy 可给 decimal_places（0–18）与已审依据 basis。只有精度确知才能加。SQLite REAL 必须唯一回转为声明网格的数字，台账保留原 binary64 十六进制，不宣称复原已丢掉的尾零、字串、符号或测量精度。普通文本数值使用 ASCII 点的小数/科学计数格式，超范围或未考虑的格式按核准规则处理。
- uncertainty 写实际限制。delivery.status 为成功态的契约字面量，如 ok；delivery.fields 将原 output_contract 字段映射为 status、sources、uncertainty、change_log、artifacts、main_result 中的对应渠道。原 case_id 自动保留，不允许重写；同名渠道不允许互换角色。发布器仅检查有显式 required 的简单 JSON Schema，支持所用的基础类型、required/properties/items、enum、显式边界、additionalProperties 布尔等；未知关键词、其它文件名或复杂对象要求需按真实工单改适配，不能替换官方契约。

## 字段别名：先指定原文依据，再创建执行映射

六个渠道均须各出现一次，默认按同名映射。只有别名需要下述额外步骤。由原 case 和 task 直接确认角色，在写 plan 前把证据卡单独保存；不得把 plan.delivery.fields 取反充当证据。每个别名必须出现在原 output_contract.required 或 properties 中，不能占用其他渠道规范名或 case_id。卡中 aliases 仅列改名项，方向是**角色到字段**。如以下纯示意片段（占位值不可直接运行）：

```json
{
  "case_id": "<原 ID>",
  "case_sha256": "<原 case 文件 SHA-256>",
  "task_sha256": "<原 task 文件 SHA-256>",
  "aliases": {
    "main_result": {"field":"analysis_result","source":"task.md","quote":"主结果 analysis_result（分组汇总）"},
    "sources": {"field":"data_sources","source":"description","quote":"数据来源和原始文件摘要"}
  }
}
```

source=task.md 时 quote 必须逐字包含该字段与说明，且在原 UTF-8 工单中。source=description 时取该字段 properties 内 description 的连续原文。每项为不同的单行摘录（最多 512 字符），需能支持其含义。卡为 UTF-8 JSON，至多 32 KiB。执行计划仍用**字段到角色**，以上示例需在 delivery.fields 内把 main_result:main_result 和 sources:sources 改作 analysis_result:main_result 和 data_sources:sources，其他四项保持不变。每步均追加 --roles /app/work/roles.json。成功时 quality.json 留存卡和规范化摘要，复核会重读文件，不允许事后换卡；只摘需交付且允许披露的原文。

程序核对工单指纹、摘录存在性、角色覆盖、实际字段值和结构，并不自动理解自然语言。错误的角色解释若在卡与计划中同时出现仍可能漏过。角色无可靠依据、需重复/拆分渠道、不同嵌套结构或合同不适配时，保留已验证产物并独立按工单检查，不能把 partial 当成成功，也不要删掉原工单字段或自创引文来过检查。

## 三步运行及产物

    python3 -B examples/make_demo.py demo
    python3 -B chain.py run --case demo/case.json --task demo/task.md --source demo/data.csv --plan demo/plan.json --out demo/work
    python3 -B chain.py verify --case demo/case.json --task demo/task.md --source demo/data.csv --plan demo/plan.json --out demo/work
    python3 -B chain.py publish --case demo/case.json --task demo/task.md --source demo/data.csv --plan demo/plan.json --out demo/work --dest demo/delivery

预期（纯合成演示）：6 条入账、4 条纳入、A/B 各 2 条、1 重复、1 缺失；B 有 1 条保留复核。运行入口不覆盖既有目录，publish 只写不存在或空目录。真实报告为描述性统计：精确和、均值、中位数和边界；均值不能精确写作小数时用约分分数。图示上的点是均值，线是观测范围，不是置信区间。若工单另要求单独的独立效应估计或特定出版级图型，不以此默认输出作答。

source_audit.jsonl 每源行记录存储类型、样品、原值、处置和原因；clean.csv 为纳入清单；group_summary.csv、figure.svg、report.md 与纳入记录摘要绑定。quality.json、query.txt、plan.lock.json 能在拥有原案和原源的情况下复算，不擅自额外发布原库其它列。result.json 依受支持的合同生成。COMPLETE/FAILED 是工作区状态标记，发布验证比对实际文件和源重算，失败目录不能走 publish。跨运行时版本可能质量记录不同，应独立复核实质结果；Linux 与其他渲染环境的字体表现不可代认。本脚本不代替独立人工判定工单语义。

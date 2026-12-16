# 可执行接口

    python3 -B sqlite_chain.py run --db snapshot.sqlite --order order.json --out fresh
    python3 -B sqlite_chain.py verify --db snapshot.sqlite --order order.json --out fresh

运行目录须未存在。verify 不写文件；只消费绑定正确且完成的结果。依赖 Python 3.10+ 和 SQLite 3.31+（需要 trusted_schema）。

## 输入

从工单独立冻结 order.json：case_id、source_sha256、table、id_column、cohort_column、value_column、target、unit。维持初始 SQLite 快照，不取结果倒推源哈希/字段。示意表：

    CREATE TABLE observations(record_id TEXT PRIMARY KEY, cohort TEXT NOT NULL, value TEXT NOT NULL);

按明确授权把表绑定为 observations、三个列分别 record_id/cohort/value、指定目标如 B、单位如 MPa。稳定记录键为 ASCII 字符串或整数；源测量使用 SQLite INTEGER 或保留原记法的非负十进制 TEXT。没有核准精度依据的 REAL、空队列、未封存数据库、视图、虚拟表、行键冲突或列缺失下失败，不做自动清洗、归一化、单位换算或统计推断。目标不超过 2000 行。示意：目标两条为 2、6 则计数 2、和 8、均值 4，图应有两个对应记录键的点；这不是正式案例。

## 输出与恢复

- rows.csv 保留选中记录和原值；stats.json 精确和与均值（字符串，非有限小数的均值用有理分数）。
- figure.svg 生成每条记录的真实圆形对象，带记录键和测量值；verify 的 visible_marks 是实际 SVG 圆节点计数，不是独立像素连通区。密集点可以重叠，超过 12 条不保证全标键名，更不能据此声称逐点视觉分离；有视觉要求时另做真渲染目检。
- report.md 使用同一队列键值与汇总；小队列带实值表。COMPLETE.json 带冻结订单、源快照、实际选样和四个阶段哈希，最后在同目录原子发布完成标记。hash 图自洽不能代替复跑原查询与实际产物比较。
- FAILED.json 记失败阶段和可保留部分，并且优先于任何后来复制的完成标记；没有有效的完成标记也不发布。修复后在新目录运行。工具不自动断点续跑，也不开放任意 SQL 执行、外部数据上报或移动原始数据库。把真正完成的产物按官方工单适配，不把本地示例当正式答案。


## v0.2：可选的 REAL 存储兼容

优先使用原始十进制 TEXT/INTEGER；无精度证据不猜，也不能用 SQL CAST/printf 将真实的浮点误差、尺度或缺失值抹掉。仅在原始文件或独立已审字典证明该列以固定小数位记录、且导入即按常规 binary64 四舍五入转换时，才可给冻结工单附加：

```json
"real_policy": {"decimal_places": 1, "basis": "独立审核的工单、已核对的字典/原文件位置"}
```

该字段对一个工单中选定的一个测量列生效；支持 0–10 个小数位和既有的非负测量范围。脚本不认证 basis 文本真伪，复核者须在运行之前独立核对。不能据 SQLite 的 REAL 类型、最常见小数位或 UCI 网站变量类别自动推断。用原始 binary64 精确值找候选，再做回转及相邻候选碰撞检查；不在网格、存在碰撞、无穷、超范围或来源未封存均停在查询阶段，不发布完成标记。

带 policy 时行表列变成 `record_id, decimal_value, sqlite_storage, original_binary64_hex`；其中十六进制是 SQLite 实际读出的表示，而非原始输入字串（SQLite 本身可能已丢失原字串、尾零或负零符号）。保留原库 SHA-256 与独立工单摘要；发布标记还绑定来源类型和浮点记录摘要。无 policy 时 v0.1 兼容：TEXT/INTEGER 案件输出字节不变。

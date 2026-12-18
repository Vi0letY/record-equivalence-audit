# 声明式均值对比 v0.4

适合一张同量纲、按行观察的长表。只回答给定设计下、预先认可的均值差问题；不按样本显著性反选方法，不自动识别研究设计或报告格式。

## 运行与自查（均为合成示例，不是正式案例）

在 Skill 根目录，以 Python 3.10+ 和现有 SciPy 执行。实测 Python 3.12.16、SciPy 1.17.0；脚本不用网络、随机数或安装器。独立复用可在自有虚拟环境安装该 SciPy 版本；评测时只用预装工具，缺库如实标记。使用未存在的输出目录：

```sh
python3 -B scripts/stats.py --plan examples/plan.json --data examples/data.csv --case-id example-only --out new-independent
python3 -B scripts/stats.py --plan examples/paired-plan.json --data examples/paired.csv --case-id example-pairs --out new-pairs
```

第一例 A=12、13、14，B=6、7、8。示意：8 行中一条数值缺失码、一条精确重复；有效量各 3，A−B=6 mV，Welch t≈7.348，df=4。第二例 5 对 after−before 均为 0.1 mV。示意：逐对差保留，差值方差为零，报告 not_estimable / zero_standard_error；**没有** t、p、推断区间。复核方法：以不同新目录复跑，比较账本、统计、报告，按对应行键手算一对差。退出 0 表示流水线结束，不等于可作结论；先检查 result.json 的 status。输入配置错误等通常退出 2，检查 reason；环境或目录失败应另记日志。

## 计划字段

- `source_type` 取 csv（UTF-8、首行列名）或 sqlite（指定 `table`，仅孤立只读稳定快照；表名使用简单 ASCII 标识符，不执行自定义 SQL）。只接收纯标量文本或数值；不支持 BLOB、活跃的 WAL 或 journal。不要删除数据库侧文件规避限制。
- `value` 是测量列，`unit` 由数据字典提供；真实无量纲才写 dimensionless。输入不混单位。`group` 是组列，`groups` 为 2–10 个去首尾空白后唯一的字符串标签，列表外的组不参与。标识列统一为同一存储类型；不以混合类型编码区别两个同名对象。 SQLite 在声明组范围内检查观测键和配对键各列：发现同一列混有 INTEGER、REAL、TEXT 等存储类别时暂停描述、配对、推断和出图，不把同键的 `1` 与 `1.0` 当两条，也不猜如何归并。records.json 中的 `identifier_storage` 保留原存储类别、原值与 REAL 的十六进制；result.json 的 `quality.identifier_storage_conflicts` 记录相关列及类别计数。核对字典后再给一致标识的独立输入。空键不当作一种编码；范围外记录不影响本项判定。
- `record_key` 为一条原始观测的唯一键列列表；`duplicate_policy` 取 reject 或 drop_exact（只在全行一致时保留第一次）。`missing_numeric` 必填列表，按十进制数值对照；`missing_text` 可选字符串列表，去首尾空白后精确匹配。空白和 NULL 视为缺失。异常量可选 `outlier_rule:"tukey_flag_only"`：有效 n≥4 按各组线性分位数位置 (n−1)p、越出 1.5×IQR 围栏标记保留，边界不标，IQR=0 时与四分位不同的点仍标。规则不匹配请另做，不改原表。
- `design` 为 independent 或 paired。配对时必须另指 `pair_key` 及恰好两组，组内唯一，完整对才用于统计。配对按前组减后组；样本少于三对或独立一组不足三条则不估计。独立组用不要求方差齐性的 Welch t；配对 t 考察对间差值的独立性和分布，不假定两组相互独立。设计或样本不满足方法要求时，不把脚本的数值当有效推断。
- `contrasts` 为有方向的组对，例如 `[["B","A"],["C","A"]]`，每项前减后；配对按 groups 原顺序。兼容旧计划，未写时会按组序做所有两两对比，因此新工单建议始终列明。双侧检验零均值差；`confidence` 默认 0.95，须在 (0.5, 1)。批次至少两项且各项都可估计时对已声明的组对做 Holm 校正；点对点 CI 仅针对该组对，不覆盖整族。组间标准化量为描述性合并 SD 的 Cohen d，配对为差值 SD 的 dz，均不作小样本校正；不提供标准化量的推断区间。
- `omnibus:"welch_anova"` 仅用于独立三组及以上的整体检验。只要整体检验时另传 `"contrasts":[]`；要后续比较则明列。组别方差为零或 n 太小，不作整体推断。默认 `"diagnostics":"none"`，工单明确授权才改为 `"shapiro"`：对独立组各自或配对差做 Shapiro–Wilk 辅助诊断（3–5000 个非恒定观测，线性标准化后输入 SciPy）；不能证明正态或作为自动换方法的开关。需要其他指定检验、方差齐性检验或图形诊断时另按工单补充。

## 数值证据与适用边界

CSV、SQLite TEXT、整数以十进制解释，可带科学计数法（最多 256 字符，十进制元组指数绝对值不超过 160，最高有效位量级不超过 120）；先转有理数，再按键作差、中心化、算方差和四分位数。差值全同的零标准误**不靠容差判断**。原始值见 raw；decimal_value 是十进制数值，不替代原始有效位。标准误、分布尾部、分位点及输出数值是近似；精度越界时不可强称 p=0。exact_difference_ratio 与 se_squared_ratio 是精确比值字符串。若极窄区间的二进制浮点端点显示相同，以 ci_low_text、ci_high_text 或中心±margin 为准；额外位仅供复算，不代表仪器精度。

SQLite REAL 是二进制近似，无法恢复测量原文。配对时要求独立依据声明 `real_places`（0–24 的整数，十进制网格小数位），仅接受恰有一个网格点可回转到该存储值；不得看结果倒推位数。不能确认则 partial。独立组未声明时只按该 REAL 的可回转十进制表示复算，stored_hex 保留存储证据，不据此断言网格精度。极端范围或病态输入须另行高精度核验。

## 输出

records.json 为带键逐行账本。CSV 的 input_record 是从 1 开始的数据记录序号，不一定等于物理行号。SQL 使用声明键、再按剩余列排序，每列先按存储类别名再按值（文本 BINARY）；记录号不是 SQLite rowid。配对身份无争议时，pairs.json 列明完整对及其两个记录号和前减后的精确十进制差。result.json 记录计划与来源摘要、软件版本、统计量、质量和限制；report.md 从同源结果生成。遇未决冲突，保留行级证据，暂停推断。

可选 `plot:"group_box_range"`：groups.svg 箱体表示 Q1–Q3，竖线为中位数，横线端点是实际最小/最大值，不是 Tukey 围栏；仅用于简短组名的描述性比较。若轴需偏移，以轴上方的 offset 说明为准。按实际工单核验渲染、字号、单位和适用性；该图不是配对连线图、单独数据点或发表版预检。本工具输出是附件，不是通用官方 schema。

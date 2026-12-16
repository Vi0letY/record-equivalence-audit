# 自定义交付列的薄适配

只适用于已通过核心复算的单张长/宽表审查输出，源 JSON 含 aggregate.py 生成的 records。它将已审查记录投影到工单列名、顺序和分隔符，不重算，不补行，不猜数据，不验证工单是否已覆盖全部任务。正式摘要仍须按工单另写并复核。

JSON 规格的 columns 为有序数组。每列 name 是目标列名，path 为记录中的原键路径数组，例如 ["raw","lot"] 保留字面原值；["value"] 取审查后的规范值。可选 null 指定空值文本（默认空串），values 明确给出字符串状态翻译完整表。delimiter 可为逗号、制表符或分号。选择输出路径必须尚不存在。CLI：
    
    python -B SKILL_DIR/scripts/delivery_table.py export WORK/audit/result.json WORK/map.json OUTPUT/required.tsv
    python -B SKILL_DIR/scripts/delivery_table.py verify WORK/audit/result.json WORK/map.json OUTPUT/required.tsv

verify 逐字节确认投影与实际文件一致，不替代原表独立覆盖检查或正式 JSON 契约检查。跨表合并、动态来源列、图表和统计结论另按工单处理，不能用重复或缺失的记录硬凑。

如果 CSV/TSV 保留原行与指标列，且存在规范值或单位字段，还需跑 [独立列语义检查](semantic-delivery.md)。当前脚本的投影 verify 能检查文件与映射是否一致，不能证明映射的含义写对。

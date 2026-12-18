"""Create separate synthetic example inputs, never official results."""
from hashlib import sha256
from pathlib import Path
import json
import sys

d=Path(sys.argv[1])
d.mkdir(exist_ok=False)

def text(name,note):
    p=d/name
    p.write_text(note,encoding="utf-8")
    return sha256(p.read_bytes()).hexdigest()

fields=["status","artifacts","sources","uncertainty","change_log","main_result"]
case={"case_id":"local-demo", "output_contract":{"type":"object","required":["case_id"]+fields}}
case_sha=text("case.json",json.dumps(case,ensure_ascii=False,indent=2))
task_sha=text("task.md","合成示例：按组描述；同键同组等值去重保留较小源键；NR 缺失；值低于 0 或高于 20 无效；大于 9 保留复核。\n")
data_sha=text("data.csv","rid,sample,group,reading\nr1,s01,A,2.0\nr2,s02,A,4\nr3,s03,B,8\nr4,s04,B,10\nr5,s01,A,2\nr6,s06,B,NR\n")
plan={
 "case_id":"local-demo","case_sha256":case_sha,"task_sha256":task_sha,
 "source":{"format":"csv","sha256":data_sha,"provenance":"本地自建演示 CSV，非真实观测"},
 "columns":{"row":"rid","sample":"sample","group":"group","value":"reading"},
 "metric":{"label":"Reading","unit":"synthetic units"},
 "groups":[{"storage":"text","raw":k,"label":k,"include":True} for k in ("A","B")],
 "clean":{"missing_text":["NR"],"missing_numeric":[],"null_policy":"missing","invalid_policy":"exclude",
          "valid_range":["0","20"],"review_range":["0","9"],"duplicate":"identical_keep_first",
          "basis":"随附合成任务，仅作接口演示"},
 "analysis":{"method":"group_descriptive","basis":"仅做分组描述，见示例工单"},
 "uncertainty":["合成演示、没有总体推断。"],
 "delivery":{"status":"ok","fields":{k:k for k in fields}},
}
text("plan.json",json.dumps(plan,ensure_ascii=False,indent=2))

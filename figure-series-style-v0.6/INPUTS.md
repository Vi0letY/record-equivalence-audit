# 运行接口

Python 3.10+ 与 Pillow；确认标题可见范围或导出 PNG 时需已有的 Inkscape。先查实际环境，不自动安装、不联系第三方接口。生成器只接收已核对的 PNG；实际生图/参考编辑步骤由宿主 Agent 按环境资源清单执行。只在新的输出目录运行，父目录须已存在。

    python -B /skills/weekly-skill/series.py build --case /input/case.json --task /input/task.md --lock LOCK.json --style STYLE.json --assets APPROVED.json --out /app/output/series
    python -B /skills/weekly-skill/series.py verify --case /input/case.json --task /input/task.md --lock LOCK.json --style STYLE.json --assets APPROVED.json --out /app/output/series

这三份配置须从真实工作单及原图整理，在绘制前核对，置于产物目录外。下面值只是 schema 形状，不可拿去填真实案。保留输入和版本，修改工单后应重审锁定表。

## LOCK.json：锁事实和结构

    {
      "profile": "g01-linear-lock-v1",
      "case_id": "<实际 case_id>",
      "case_sha256": "<实际 case.json 文件 SHA-256>",
      "task_sha256": "<实际 task.md 文件 SHA-256>",
      "asset_roles": {
        "sample": {"asset_id": "sample-01", "source_ref": "<原素材或任务中的真实指向>"},
        "reader": {"asset_id": "reader-02", "source_ref": "<原素材或任务中的真实指向>"}
      },
      "figures": [{
        "id": "A", "title": "<原图标题>", "source_ref": "<原图定位>",
        "orientation": "lr", "canvas": [850, 350], "preview": true,
        "nodes": [
          {"id":"a1","role":"sample","anchor":[170,168],"lines":["<原文>"],"source_ref":"<原图的对象位置>"},
          {"id":"a2","role":"reader","anchor":[680,168],"lines":["<原文>","<原数值及单位>"],"source_ref":"<原图的对象位置>"}
        ]
      }]
    }

ID 写成短英数字与中划线/下划线；显示文字可以 Unicode。节点依原连接顺序列表。lr 是左→右，tb 是上→下，位置用 SVG 像素坐标。只支持单条正向、无分叉的相邻链接；节点锚点来自原图，不能为了通过布局检查偷偷改。标题保留原文（去首尾空白后最多 60 字符，含空白最多 120），每节点 1–2 行短标签，图最多 8 节点；超出范围或遮挡的工单用合适的非破坏编辑方式并实报。preview 为 false 时不返回 PNG。

## STYLE.json：随系列保留样式

    {
      "version":"<已确认版本>", "font_family":"<实际可用字体>",
      "ink":"#223b4d", "muted":"#4c606a", "accent":"#3c7d79",
      "paper":"#fbfdfd", "rule":"#dce7e8", "icon":108, "primary":24, "detail":19, "title":28
    }

以实际参考规则确定，不能用示例青绿替代题设颜色，也不能把科学生物/数值含义编码视为装饰色任意替换。当前样式统一文字与边，角色识别主要来自批准图标。字体名可核对，实际字体覆盖不由本脚本宣称。

## APPROVED.json：由素材版本冻结实际文件

    {"approved":{
      "sample-01":{
        "file":"sample-v1.png", "version":"v1", "sha256":"<PNG 实际 SHA-256>",
        "source_ref":"<必须与角色的原始来源相符>", "provenance":"<输入原件或实际图像模型调用的证据>",
        "review_note":"<实际看过什么，以及还未确认什么>"
      }
    }}

每个角色都要绑定存在、同目录的批准 PNG。本数字工具没有生图能力，也不联网。镜头/来源不适用于传给模型时保持本地，不能假造变体。合成证明的模型来源和原正式工单必须隔离。

## 输出与验证

每张图有同名 SVG，需预览时另有同名 PNG（2×画布尺寸，本工具不宣称投稿级 DPI/色彩空间）。series-map.json 包含逐节点实际素材 SHA、版本、来源及保护文字与锚点，series-style.json 可跨图复用。验证解 SVG 内实际图标、读取字号、标签、横纵位置与箭头几何；PNG 会打开解码并核对尺寸及证据摘要。series.py 不单独比较 PNG 的全部像素；如果交付 PNG，应运行 series_readback.py 独立复渲，且须再核对真实 case 的 result.json。

v0.3 用本机 Inkscape 采样实际标题的透明渲染墨迹。build/verify 的成功回执列出 title_ink_boxes_2x_px，各为 [左, 上, 右, 下] 半开边界；该检测不写入正式图件及版本清单。若墨迹超出 2× 画布，退出码 2（TITLE_CLIPPED）；缺 Inkscape/无可靠墨迹时退出码 2（TITLE_REVIEW）。没有 Inkscape 时仍可保留已生成的 SVG 草稿，但若需 PNG 不会假装已导出，整批不得写为完全通过。此检测不验证字形覆盖、字距美观、节点标签裁切、文字与底色可读性，也不承诺其它渲染器结果一致。

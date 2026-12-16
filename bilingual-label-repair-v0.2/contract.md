# 使用合同（v0.1）

候选只做题面的一段：原图局部清底后的受控回贴，以及输入给定文本的可编辑排版与检查。由运行环境里真实可用的图像模型完成清底，脚本不包含厂商接口、不持有凭证。公开资源页不保证特定图像 API；读取现场 `environment/resources.yaml`。目标图不必额外生成未要求的语种。

## 示例（合成格式例，不是活动案例）

位置 `[left,top,right,bottom]`，像素、左上原点，右/下不含。每个目标的 `cleanup` 是允许模型清旧字的矩形，`slot` 是允许新字的矩形，二者可重叠但不能交叠其他标签或保护区。字号是最终输出像素；原工单以印刷点表示时，用确认的最终 DPI 换算像素并保留换算记录。 `min_px` 是输入给定的字号底线，不用随便改小解决溢出。

```json
{
  "case_id":"example-label-01",
  "languages":["en"],
  "protected":[[50,200,650,400]],
  "labels":[{
    "id":"temperature",
    "object":"sensor on the left",
    "cleanup":[50,30,330,70],
    "slot":[50,25,420,150],
    "min_px":19,
    "max_px":28,
    "pad":8,
    "max_lines_per_language":2,
    "color":"#19324A",
    "text":{"en":{"exact":"Sampling temperature ≤25.0 °C","locks":["≤25.0 °C"],"font":"Liberation Sans"}}
  }]
}
```

```sh
python3 -B scripts/label_guard.py mask --original /input/figure.png --job /app/work/labels.json --output /app/work/mask.png
# 使用本案获准的现场图像工具：参考原图 + 蒙版，只清底，不生成新标签。
python3 -B scripts/label_guard.py compose --original /input/figure.png --cleaned /app/work/model-clean.png --job /app/work/labels.json --output /app/output/labels
python3 -B scripts/label_guard.py audit --original /input/figure.png --job /app/work/labels.json --png /app/output/labels/figure.png --svg /app/output/labels/figure-editable.svg --output /app/output/label-audit.json
```

输出目录或报告文件不得先存在。返回 0 表示已执行所示本地检查，2 表示保留审核报告且需要修复，1 表示工具、输入或预检失败。 `label-ledger.json` 是脚本中间台账；把 `label-audit.json` 关键条目、实际产物位置和模型调用结果映射至原 `output_contract`。原图和清底图像尺寸必须一致；模型以固定尺寸画布工作时，先用受控偏移嵌入原图，按记录裁回且验证配准，不能盲目拉伸清底图。带非默认 EXIF 方向的图须先统一方向后重新量坐标。

## 何时不能声称已接受

- 这不是 OCR 或图像理解器，只验证工单点名的标签，不自动识别图中原有文字。蒙版划错、底图残字、模型在蒙版内改掉图形以及颜色接缝只能靠原图对照与目视复核。科研线条与旧字重叠时，不可宣称能够自动分离。
- 守门的“外区 0 改动”指解码 RGBA 像素，不证明所有图形语义正确。SVG 文本是真文本，需要相同字体才能在另一台机器显示一致；提供实际 PNG 作为稳定图稿。不同字体/渲染器可能导致字形轮廓小差异。
- 字体当前支持可用目录中的真实 Fontconfig 字体，固定正文字体。长英文词或单位锁不能截断；单槽无解就指出需要空间，不退到更小字号。字号/位置验证用 Pillow 的[真实文本锚点与字形尺寸](https://pillow.readthedocs.io/en/stable/handbook/text-anchors.html)，不为其他编辑器承诺相同字形结算。
- 不自行调用未授权的在线识别/翻译服务，不写模型身份或工具调用凭证。合成模式只证明蒙版回贴和排字组件正确，不是正式模型表现。


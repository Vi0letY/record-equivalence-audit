---
name: figure-export-preflight
description: 导出和预检已有 Matplotlib 科研图。按真实工单核验 TIFF 物理尺寸、DPI、颜色、压缩、可解码性和画布裁切风险。
---

# 科研图导出与成品预检

先读实际工单和输入配置。仅对可信的本题作图脚本，在平台允许的隔离工作区执行，禁止读取其他目录或账号。Python 脚本应提供 make_figure() 返回 Figure。不要为图稿虚构数据和文字，不改原脚本。优先用本包入口（Python 3.10+、Matplotlib、Pillow，详见 requirements.txt）：

    python -B export_artwork.py 要求.json 作图脚本.py 空输出目录

v0.3 可执行 TIFF、PDF 和 EPS。PDF 成品渲染检查需要可用的 Poppler pdftoppm，否则该项不能通过。导出前建立工单字段映射，内部规范为 file_name、format、width_mm、height_mm、dpi、mode、compression，可带 transparent、max_bytes、case_id，参见 examples。毫米、分辨率和颜色不可猜；其它原始约束独立列存，未知字段交给预检显式标未测，不能静默丢弃。如需依题面补格式字段、result.json 的平台契约或独立软件要求，按实际工单适配，不能伪装已通过。

先按物理尺寸和 DPI 渲染实际 Figure，不用 tight 自动裁剪。将图写到空目录，再从成品读回实测 DPI、尺寸、像素、模式和压缩。画布文字包围盒只查边缘风险，不证明字形完整、语义正确或第三方软件兼容。损失来源在报告中单列；不得借改 DPI 标签宣称恢复源图细节。TIFF 不意味着矢量或嵌入字体可用。未经实测的线宽、特定 ICC 或 PDF/EPS 等要求，不得标通过。

## PDF
PDF 使用 format=PDF，file_name 为 .pdf，填实际 width_mm/height_mm。按工单明确需要再填 embed_fonts=true、keep_vector=true、max_bytes。用成品页面的 MediaBox/CropBox、字体资源中的 FontFile 字段、描边路径和 Poppler 成品渲染作为证据；存在矢量路径不能证明所有内容是矢量。PDF 不存在统一页面 DPI，不能拿 savefig 的 dpi 冒充成品实测；要求内嵌栅格 DPI、线宽、透明或特定外部兼容时，仍须专门检测，当前不冒通过。

## EPS
format=EPS、file_name 为 .eps，使用真实毫米尺寸。独立读取成品 EPSF/DSC 的 BoundingBox/HiResBoundingBox，再用可用的 Ghostscript 安全模式重渲染可信任务中的成品。通过 PATH 上的 gs/gswin64c 或仅在当前测试进程的 S06_GHOSTSCRIPT 指定可执行文件；没有此工具则如实在报告标未渲染。记录是否有源图半透明风险，不声称 EPS 保留 Alpha。当前不把 DSC 或一次渲染当作字体、线宽、矢量保留或外部软件兼容的证明。

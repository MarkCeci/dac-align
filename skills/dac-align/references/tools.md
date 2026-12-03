# 对照图和检查记录

工具只帮助准备证据，不自动证明 Logo 正确或视觉合格。输入与原稿只读；输出必须使用新文件或新目录。清点、候选和修复见 [inventory.md](inventory.md)、[detection.md](detection.md)、[batch-scan.md](batch-scan.md)、[planar-repair.md](planar-repair.md)。

`scripts/logo_compare.py` 可依据手工 JSON 区域生成原图、清底和成品的局部对照；查看脚本 `--help` 获取字段。其边界 `box` 是图片像素 `[左, 上, 右, 下]`，不要将它与其他工具的 `[左, 上, 宽, 高]` 混淆。实际打开预览并检查，变化数值不等于合格。

`scripts/logo_ledger.py` 可将手工填写的记录转换为报告；以脚本开头说明和 `--help` 的字段格式为准。逐项记录文件、页面、位置、使用的用户原稿、现场条件、处理状态、证据及限制；共享图在每个实际出现位置分别记录。程序无法判断人工视觉检查是否真的发生。

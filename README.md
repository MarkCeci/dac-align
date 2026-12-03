# dac-align

根据使用者提供的 Logo 原稿，检查并修正图片、PPTX 和 PDF 中对应的标识。每次任务由使用者提供自己的原稿，无需预设品牌或内置 Logo。

## 使用

在 Codex 中提供 Logo 标准原稿，以及待检查的文件或文件夹，然后说明是只检查还是需要修正。例如：

> 使用 $dac-align，以我提供的 Logo SVG 为标准，检查并修正这份 PPT 中的对应标识。尽量保留原来的颜色、大小、位置和设备透视；原文件保留，另存结果，并列出需要复核的位置。

可提供多个品牌或版本，说明各自对应关系；多色 Logo 请说明沿用目标素材颜色，还是保留原稿的配色。优先使用可渲染的 SVG 或清晰透明 PNG。用户提供的原稿及资源不会默认覆盖。

## 安装

在 GitHub 仓库页面选择 **Code → Download ZIP**，解压后将 `skills/dac-align` 文件夹整体复制到 Codex 技能目录。macOS 的默认目录为 `~/.codex/skills/`；完成后路径应为 `~/.codex/skills/dac-align/SKILL.md`。如果使用自定义 Codex 主目录，请复制到该目录下的 `skills/`。新建会话或重启 Codex 后，即可使用 `$dac-align`。

## 功能与边界

- 对图片、PPTX 和 PDF 进行资源清点，辅助定位疑似标识，并记录页码和位置。
- 根据用户提供的权威原稿核对字形、组合、配色、位置与透视；支持只检查或检查后修正。
- 对可靠可处理的位置先清除旧标、检查底图，再合成原稿；交付前检查最终文件、局部效果和共享媒体的实际显示。
- 列出未检查、待确认或无法可靠修复的位置。动态媒体、特殊透视和工具或字体缺失会影响检查范围。

附带的候选检测仅基于透明 SVG/PNG 的外轮廓，不保证找全，也不能确认多色内部细节。分阶段平面修复工具仅适合简单背景以及允许统一重染的单色透明原稿。多色、渐变、曲面和低清素材需要适配及视觉复核，不应承诺自动无痕。

## 依赖与测试

技能说明可直接由 Codex 读取；辅助脚本按需要使用 Python、Pillow、NumPy、OpenCV。SVG 渲染还需要 Node.js 与 `sharp`，PDF/PPT 盘点或渲染可能需要 PyMuPDF 和 LibreOffice。缺少依赖时，脚本应明确报错或记录未检查范围。

在安装好相关依赖后，从仓库根目录执行：

```bash
python3 -m unittest discover -s skills/dac-align/scripts/tests -v
python3 skills/dac-align/scripts/test_logo_compare.py
```

测试素材均为生成的抽象几何图形，不包含真实品牌标识或客户素材。

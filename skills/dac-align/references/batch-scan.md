# 批量盘点和候选扫描

`scripts/logo_batch_scan.py` 为图片、PDF 和 PPTX 渲染页面、盘点并进行候选搜索，传入本次用户指定的透明 SVG 或 PNG 原稿。输出新目录中的索引、渲染、候选和标记图；输入和原稿不变。页码从 1 开始，未提供 `--pages` 时处理所有页。

```bash
python3 scripts/logo_batch_scan.py '/待检/文件或文件夹' \
  --logo '/原稿/logo.svg' --out '/临时/批量检查' --pages 1,3-5 \
  --min-width 30 --max-width 320 --angles=-8,0,8
```

检查 `scan-index.json` 的覆盖、失败、跳过、页数、候选上限与渲染限制；参照 [detection.md](detection.md) 验证候选，不能把检测当成视觉结论。PNG/SVG 只按外轮廓搜索，颜色及多色内部形态另行检查。PPT 需要可用的 LibreOffice 及转换支持；PDF 需要 PyMuPDF。环境缺失、字体替换、隐藏页、动态视频和裁剪/遮挡会限制结果，须列出无法检查的具体页和位置。输出图坐标为渲染像素，不是 PPT 原始坐标。

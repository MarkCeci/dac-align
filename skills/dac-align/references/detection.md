# 用户原稿的候选定位

`scripts/logo_detect.py` 只读搜索用户指定的**透明 SVG 或透明 PNG**的外部轮廓，可接收多份原稿；它不修改输入，不识别品牌，也不验证细节。彩色原稿可以用于轮廓定位，但相同轮廓下的颜色、内部分割、文字或组合差异不一定能识别。背景不透明、原稿不可渲染或透明形状不可靠时，请使用其他兼容方法和视觉检查，不得将其视为不存在 Logo。

```bash
python3 scripts/logo_detect.py --image '/临时目录/待检图片.png' \
  --logo '/本次提供的原稿/logo.svg' --min-width 30 --max-width 300 \
  --angles=-8,0,8 --output '/临时目录/候选.json' --preview '/临时目录/候选.png'
```

依赖 OpenCV、NumPy、Pillow；SVG 渲染还需要 Node 和 sharp。`--logo` 可重复。坐标是输入图片存储像素，需对 EXIF 方向和页面渲染空间分别核对。分数不代表概率，全部候选均为待核；相似度、OCR 和检测失败均不能判定品牌身份或排除漏检。检查 `candidate_limit_reached`，按需要调整尺寸、旋转、分辨率和阈值，逐页逐图目视检查包括候选之外的区域。

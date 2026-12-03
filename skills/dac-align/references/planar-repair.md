# 分阶段平面 Logo 修复

`scripts/planar_logo_repair.py` 仅辅助处理**单色、透明的 SVG/PNG 原稿**及简单平面、可分离单色旧 Logo。它将原稿轮廓统一着色，仅适合经确认允许使用目标色的单色原稿；多色、渐变、图案细节、带底色或不透明原稿不能用它统一重染。复杂光照、金属、曲面、遮挡、低分辨率或不可靠底图需采用其他合适方法；不可假设四点投影一定贴合曲面。输入保持只读，各输出须为不存在的新目录。

1. 生成候选蒙版，实际检查并覆盖旧字、光晕及阴影，保护邻近内容：

```bash
python3 scripts/planar_logo_repair.py mask --image '/原图.png' \
  --region '[100,80,430,160]' --color F0ECF2 --tolerance 50 --expand 4 --out '/临时/蒙版'
```

2. 仅在确认蒙版和简单平面后清底，实际查看底图及周边，确认无残影、接缝或纹理破坏：

```bash
python3 scripts/planar_logo_repair.py clean --image '/原图.png' --mask '/临时/蒙版/candidate-mask.png' \
  --region '[100,80,430,160]' --out '/临时/清底' --mask-reviewed --flat-scene
```

3. 确认单色原稿允许按目标色重染，并核实底图和四角后合成：

```bash
python3 scripts/planar_logo_repair.py compose --prepared '/临时/清底' --logo '/本次原稿/logo.svg' \
  --quad '[[110,100],[410,100],[410,162],[110,162]]' --color F0ECF2 \
  --out '/临时/结果' --clean-reviewed --geometry-reviewed --monochrome-reviewed
```

四角顺序左上、右上、右下、左下，须按真实表面和原稿可见轮廓确定；示例坐标不适用于其他画面。可用 `--color-sample` 从旧字采样，勿采背景。各 reviewed 参数是操作者的事实声明，不能替代实际观看。最终比较原图、底图、成品与源 Logo，检查边缘、缺口、光照与相邻内容。图片颜色配置、方向、透明度或元数据不受支持时工具会拒绝，按提示采用可保留的替代方法或列待核；不保证修复无痕。

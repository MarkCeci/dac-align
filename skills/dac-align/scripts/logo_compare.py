#!/usr/bin/env python3
"""Create localized before/after evidence; human visual review is still required.

Requires Pillow. Boxes use image pixels [left, top, right, bottom], with right
and bottom excluded. Example region file:
    {"regions": [{"id": "cover-main", "box": [120, 50, 340, 95]}]}

Example:
    python3 logo_compare.py --before original.png --after result.png \
      --regions positions.json --out review --padding 20 --zoom 3

Optionally supply --clean to include the image after old-logo removal and
before SVG compositing. The output images are review aids; summary.json's
pixel counts are diagnostic only and do not establish visual correctness.
Use a fresh output directory; existing generated output is never overwritten.
"""

import argparse
import json
import math
import sys
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFont
except ImportError:
    sys.exit("Pillow is required; use a Python environment where PIL is installed.")


def arguments():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--before", type=Path, required=True, help="Original image")
    p.add_argument("--after", type=Path, required=True, help="Final image to inspect")
    p.add_argument("--clean", type=Path, help="Optional removed-logo intermediate, same dimensions")
    p.add_argument("--regions", type=Path, required=True, help="UTF-8 JSON: {regions:[{id,box:[x0,y0,x1,y1]}]}")
    p.add_argument("--out", type=Path, required=True, help="Output directory, generated files must not already exist")
    p.add_argument("--padding", type=int, default=20, help="Context and allowed-change margin in pixels (default: 20)")
    p.add_argument("--zoom", type=float, default=3.0, help="Requested magnification for second row (default: 3)")
    return p.parse_args()


def load_image(path):
    try:
        with Image.open(path) as im:
            # No EXIF orientation transform: coordinates refer to actual stored pixels.
            return im.convert("RGBA")
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read image {path}: {exc}") from exc


def load_regions(path, size):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read regions JSON {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("regions"), list) or not data["regions"]:
        raise ValueError("regions JSON must contain a nonempty 'regions' list")
    result, used = [], set()
    for index, region in enumerate(data["regions"], 1):
        if not isinstance(region, dict):
            raise ValueError(f"Region {index} must be an object")
        identifier = region.get("id")
        if not isinstance(identifier, str) or not identifier.strip() or identifier in used:
            raise ValueError(f"Region {index} needs a unique, nonempty string id")
        box = region.get("box")
        if (not isinstance(box, list) or len(box) != 4 or
                any(isinstance(x, bool) or not isinstance(x, int) for x in box)):
            raise ValueError(f"Region {identifier}: box must have four integer coordinates")
        x0, y0, x1, y1 = box
        if not (0 <= x0 < x1 <= size[0] and 0 <= y0 < y1 <= size[1]):
            raise ValueError(f"Region {identifier}: box {box} is empty or outside image {size}")
        used.add(identifier)
        result.append({"id": identifier, "box": box})
    return result


def diff_mask(before, after):
    channels = ImageChops.difference(before, after).split()
    maximum = channels[0]
    for channel in channels[1:]:
        maximum = ImageChops.lighter(maximum, channel)
    return maximum.point(lambda x: 255 if x else 0)


def count(mask):
    return mask.histogram()[255]


def font():
    for name in ("/System/Library/Fonts/Hiragino Sans GB.ttc", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, 17)
        except OSError:
            pass
    return ImageFont.load_default()


def visible(im):
    # Show alpha against a checkerboard; output retains comparison semantics,
    # not the original image's transparency.
    if im.getchannel("A").getextrema() == (255, 255):
        return im.convert("RGB")
    bg = Image.new("RGBA", im.size, (235, 235, 235, 255))
    d = ImageDraw.Draw(bg)
    for y in range(0, im.height, 12):
        for x in range(0, im.width, 12):
            if (x // 12 + y // 12) % 2:
                d.rectangle((x, y, x + 11, y + 11), fill=(200, 200, 200, 255))
    return Image.alpha_composite(bg, im).convert("RGB")


def preview(images, labels, region, crop_box, out_path, zoom, number):
    crops = [visible(im.crop(crop_box)) for im in images]
    w, h = crops[0].size
    # Bound each panel to 1600 px even when a box spans an entire large slide;
    # labels state the actual scale, so downscaled output is not called 1:1.
    base_scale = min(1.0, 1600 / max(w, h))
    detail_scale = min(zoom, 1600 / max(w, h))
    sizes = [(max(1, round(w*s)), max(1, round(h*s))) for s in (base_scale, detail_scale)]
    slot_w = max(260, *(s[0] for s in sizes))
    gap, title_h, panel_h = 12, 66, 26
    out_w = len(images)*slot_w + (len(images)+1)*gap
    out_h = title_h + sum(s[1]+panel_h for s in sizes) + 3*gap
    sheet = Image.new("RGB", (out_w, out_h), "white")
    d, ft = ImageDraw.Draw(sheet), font()
    short_id = region['id'] if len(region['id']) <= 80 else region['id'][:77] + '...'
    title = f"#{number:03d} {short_id} | original box {region['box']} | context {list(crop_box)}"
    try:
        d.text((gap, 8), title, fill="#252525", font=ft)
    except UnicodeEncodeError:
        d.text((gap, 8), title.encode("ascii", "replace").decode(), fill="#252525", font=ft)
    y = title_h
    for row, (size, scale) in enumerate(zip(sizes, (base_scale, detail_scale))):
        for j, (crop, label) in enumerate(zip(crops, labels)):
            x = gap + j*(slot_w+gap)
            d.text((x, y), f"{label}  {scale:.2f}x", fill="#252525", font=ft)
            resample = Image.Resampling.NEAREST if row and scale >= 2 else Image.Resampling.LANCZOS
            # 1x row is displayed unchanged. Magnified row exposes source pixels.
            panel = crop if size == crop.size else crop.resize(size, resample)
            sheet.paste(panel, (x, y+panel_h))
        y += panel_h + size[1] + gap
    sheet.save(out_path, format="PNG")
    return {"normal": round(base_scale, 4), "detail": round(detail_scale, 4)}


def main():
    args = arguments()
    if args.padding < 0 or not math.isfinite(args.zoom) or not 1 <= args.zoom <= 8:
        raise ValueError("padding must be nonnegative and zoom must be between 1 and 8")
    before, after = load_image(args.before), load_image(args.after)
    if before.size != after.size:
        raise ValueError(f"Image dimensions differ: before {before.size}, after {after.size}")
    clean = load_image(args.clean) if args.clean else None
    if clean is not None and clean.size != before.size:
        raise ValueError(f"Clean intermediate dimensions differ: {clean.size} vs {before.size}")
    regions = load_regions(args.regions, before.size)
    args.out.mkdir(parents=True, exist_ok=True)
    output_paths = [args.out / f"region_{i:03d}.png" for i in range(1, len(regions)+1)]
    summary_path = args.out / "summary.json"
    if any(p.exists() for p in [summary_path, *output_paths]):
        raise ValueError("Output files already exist; use a fresh output directory")
    mask = diff_mask(before, after)
    allowed = Image.new("L", before.size, 0)
    draw = ImageDraw.Draw(allowed)
    records = []
    for index, (region, out_path) in enumerate(zip(regions, output_paths), 1):
        x0, y0, x1, y1 = region["box"]
        context = (max(0, x0-args.padding), max(0, y0-args.padding),
                   min(before.width, x1+args.padding), min(before.height, y1+args.padding))
        # Pillow rectangle includes endpoint; boxes and crops are half-open.
        draw.rectangle((context[0], context[1], context[2]-1, context[3]-1), fill=255)
        images = [before] + ([clean] if clean is not None else []) + [after]
        labels = ["BEFORE"] + (["CLEAN INTERMEDIATE"] if clean is not None else []) + ["AFTER"]
        scales = preview(images, labels, region, context, out_path, args.zoom, index)
        records.append({**region, "context": list(context), "preview": out_path.name,
                        "display_scale": scales, "changed_pixels_in_context": count(mask.crop(context)),
                        "visual_status": "not_assessed"})
    outside = ImageChops.subtract(mask, allowed)
    summary = {"schema_version": 1, "before": str(args.before), "after": str(args.after),
               "clean": str(args.clean) if args.clean else None, "image_size": list(before.size),
               "padding": args.padding, "changed_pixels": count(mask),
               "changed_pixels_outside_all_contexts": count(outside),
               "note": "Pixel differences are diagnostic only; every region requires human visual review.",
               "regions": records}
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(f"Created {len(records)} comparisons and {summary_path}")
    print(f"Changed pixels outside declared contexts: {summary['changed_pixels_outside_all_contexts']}; review, do not treat as a visual verdict.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(2)

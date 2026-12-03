#!/usr/bin/env python3
"""Find candidate logo regions using user-supplied transparent SVG/PNG silhouettes.

The tool is read-only: it does not replace or edit any source image. It searches
an image (for PPT/PDF first render a page) at multiple sizes/rotations with edge
template matching. Every hit is a candidate requiring visual review, not an
identified logo or a calibrated probability. Tiny, distorted, occluded or
incorrectly redrawn marks can be missed; backgrounds and text can create false
positives. Search bounds and angles must be chosen for the actual input.

Example:
  python3 logo_detect.py --image slide.png --logo '/path/approved-logo.svg' \
      --logo '/path/approved-logo.png' --min-width 30 --max-width 300 \
      --angles=-8,0,8 --output candidates.json --preview candidates.png

Requires Python OpenCV, NumPy and Pillow, Node.js and sharp. SVG/PNG originals are user-selected. Only alpha silhouettes are compared; internal multicolour details are not independently detected.
"""
from __future__ import annotations
import argparse, json, math, os, subprocess, sys
from pathlib import Path

try:
    import cv2
    import numpy as np
    from PIL import Image
except ImportError as exc:
    sys.exit(f'Logo detection requires Python OpenCV, NumPy and Pillow: {exc}')

NODE = r'''const fs=require('fs'),path=require('path'),os=require('os');let sharp;
try{sharp=require('sharp')}catch(e){sharp=require(path.join(process.env.LOGO_SKILL_NODE_MODULES||path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'),'sharp'));}
sharp(process.argv[1],{density:144,limitInputPixels:100000000}).ensureAlpha().png().toBuffer().then(b=>process.stdout.write(b)).catch(e=>{console.error(e.message);process.exit(2)});'''


def render_svg(filename: Path) -> np.ndarray:
    # Candidate shape only: source colour and internal colour boundaries are not
    # used. Ambiguous opaque-background artwork is deliberately rejected.
    if filename.suffix.lower() not in ('.svg', '.png') or not filename.is_file():
        raise ValueError(f'Approved SVG/PNG not found or invalid: {filename}')
    if filename.suffix.lower() == '.svg':
        try:
            process = subprocess.run(['node','-e',NODE,str(filename)], capture_output=True, check=False, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f'SVG rendering requires Node.js and sharp: {exc}') from exc
        if process.returncode:
            raise ValueError(f'Cannot render SVG {filename}: {process.stderr.decode(errors="replace")[:300]}')
        arr = cv2.imdecode(np.frombuffer(process.stdout,dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    else:
        with Image.open(filename) as im:
            if im.getexif().get(274, 1) != 1: raise ValueError(f'Logo EXIF orientation must be 1: {filename}')
            if getattr(im, 'n_frames', 1) != 1 or ('A' not in im.getbands() and 'transparency' not in im.info):
                raise ValueError(f'PNG must be single-frame with an alpha channel: {filename}')
            arr = np.asarray(im.convert('RGBA'))[:,:, [2,1,0,3]]
    if arr is None or arr.ndim != 3 or arr.shape[2] != 4:
        raise ValueError(f'Artwork must render with transparency: {filename}')
    alpha = arr[:,:,3]; visible = alpha >= 160
    if np.count_nonzero(visible) < 8:
        raise ValueError(f'No opaque logo paths found: {filename}')
    if not np.any(alpha < 10):
        raise ValueError(f'Artwork has no transparent background; cannot infer the silhouette: {filename}')
    points = cv2.findNonZero((alpha>5).astype(np.uint8))
    x,y,w,h = cv2.boundingRect(points)
    return alpha[y:y+h,x:x+w]


def angles_arg(text: str) -> list[float]:
    try:
        vals = [float(v) for v in text.split(',')]
    except ValueError as exc:
        raise ValueError('angles must be comma-separated degrees') from exc
    if not vals or len(vals)>13 or any(not math.isfinite(v) or abs(v)>45 for v in vals):
        raise ValueError('supply at most 13 angles between -45 and 45 degrees')
    return vals


def make_template(alpha: np.ndarray, width: int, angle: float) -> np.ndarray | None:
    height = max(2, round(width * alpha.shape[0] / alpha.shape[1]))
    if height > 2048:
        return None
    raster = cv2.resize(alpha,(width,height),interpolation=cv2.INTER_AREA if width<alpha.shape[1] else cv2.INTER_LINEAR)
    # Positive angle corresponds to a clockwise slant on the image.
    if abs(angle)>1e-8:
        h,w = raster.shape
        rotation = cv2.getRotationMatrix2D(((w-1)/2,(h-1)/2),-angle,1)
        nw=int(math.ceil(abs(rotation[0,0])*w+abs(rotation[0,1])*h))
        nh=int(math.ceil(abs(rotation[0,1])*w+abs(rotation[0,0])*h))
        rotation[0,2]+=(nw-w)/2;rotation[1,2]+=(nh-h)/2
        raster=cv2.warpAffine(raster,rotation,(nw,nh),flags=cv2.INTER_LINEAR,borderValue=0)
    raster = cv2.copyMakeBorder(raster,2,2,2,2,cv2.BORDER_CONSTANT,value=0)
    edge = cv2.Canny(raster,40,120)
    return edge if cv2.countNonZero(edge)>=60 else None


def widths(minimum: int, maximum: int, step: float):
    current = float(minimum); output=[]
    while round(current) <= maximum:
        width = round(current)
        if not output or width != output[-1]: output.append(width)
        current *= step
    if output and output[-1] < maximum: output.append(maximum)
    return output


def iou(a, b):
    ax,ay,aw,ah=a; bx,by,bw,bh=b
    inter=max(0,min(ax+aw,bx+bw)-max(ax,bx))*max(0,min(ay+ah,by+bh)-max(ay,by))
    return inter/(aw*ah+bw*bh-inter) if inter else 0.0


def read_image(filename: Path) -> np.ndarray:
    if not filename.is_file(): raise ValueError(f'Image not found: {filename}')
    # OpenCV IMREAD_UNCHANGED ignores display orientation. Reject rather than
    # silently return boxes in coordinates a viewer displays differently.
    try:
        with Image.open(filename) as probe:
            orientation = probe.getexif().get(274, 1)
    except Exception as exc:
        raise ValueError(f'Cannot safely inspect EXIF orientation: {filename}: {exc}') from exc
    if orientation != 1:
        raise ValueError(f'EXIF orientation {orientation} is not 1; create an explicitly oriented copy before detection: {filename}')
    image = cv2.imdecode(np.fromfile(str(filename),dtype=np.uint8),cv2.IMREAD_UNCHANGED)
    if image is None: raise ValueError(f'Cannot read image: {filename}')
    if image.dtype == np.uint16:
        image = np.rint(image.astype(np.float32) / 257).astype(np.uint8)
    elif image.dtype != np.uint8:
        raise ValueError(f'Unsupported image bit depth: {image.dtype}')
    if image.ndim == 2: return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.shape[2] == 4:
        # Transparent input uses neutral gray matte for detection; visual verification
        # must still use the original transparency and actual placement.
        rgb=image[:,:,:3].astype(np.float32);a=image[:,:,3:4].astype(np.float32)/255
        return np.rint(rgb*a+127*(1-a)).astype(np.uint8)
    if image.shape[2] != 3: raise ValueError('Unsupported image channels')
    return image


def detect(image, svgs, min_w, max_w, step, angles, threshold, max_dim, per_template, top):
    H,W=image.shape[:2]; factor=min(1.0,max_dim/max(W,H))
    if factor < 1: work=cv2.resize(image,(round(W*factor),round(H*factor)),interpolation=cv2.INTER_AREA)
    else: work=image
    gray=cv2.cvtColor(work,cv2.COLOR_BGR2GRAY)
    gray=cv2.GaussianBlur(gray,(3,3),0.6)
    target=cv2.Canny(gray,35,105)
    candidates=[]
    for svg,alpha in svgs:
        for origwidth in widths(min_w,max_w,step):
            width=max(4,round(origwidth*factor))
            for angle in angles:
                template=make_template(alpha,width,angle)
                if template is None or template.shape[0] > target.shape[0] or template.shape[1] > target.shape[1]: continue
                response=cv2.matchTemplate(target,template,cv2.TM_CCOEFF_NORMED)
                # Bound work and avoid huge arrays on textured backgrounds.
                for _ in range(per_template):
                    _,score,_,loc=cv2.minMaxLoc(response)
                    if not math.isfinite(score) or score < threshold: break
                    th,tw=template.shape; x,y=loc
                    bx=max(0,round((x+2)/factor)); by=max(0,round((y+2)/factor))
                    bw=min(W-bx,max(1,round((tw-4)/factor)));bh=min(H-by,max(1,round((th-4)/factor)))
                    support=cv2.countNonZero(template)
                    rank=float(score)*min(1.0,math.sqrt(support/500.0))
                    candidates.append({'box':[bx,by,bw,bh],'logo':str(svg),'score':round(float(score),4),'rank_score':round(rank,4),'edge_support':support,'angle_degrees':angle})
                    # Prevent repeats near the same location at the same scale.
                    dx=max(2,tw//2);dy=max(2,th//2)
                    response[max(0,y-dy):min(response.shape[0],y+dy+1),max(0,x-dx):min(response.shape[1],x+dx+1)]=-1
    candidates.sort(key=lambda x:x['rank_score'],reverse=True)
    grouped=[]
    candidate_limit_reached=False
    for item in candidates:
        # Duplicate and overlapping variants belong to one region. Preserve
        # different SVGs as alternatives instead of silent identity selection.
        hit=next((g for g in grouped if iou(item['box'],g['box']) >= .35),None)
        alt={'logo':item['logo'],'score':item['score'],'rank_score':item['rank_score'],'edge_support':item['edge_support'],'angle_degrees':item['angle_degrees']}
        if hit:
            if all(a['logo'] != alt['logo'] for a in hit['candidates']) and len(hit['candidates'])<5:
                hit['candidates'].append(alt)
        elif len(grouped) < top:
            grouped.append({'id':f'candidate-{len(grouped)+1:03}', 'box':item['box'], 'candidates':[alt],
                            'status':'needs_review', 'note':'图形相似度仅作排序，不是概率；须目视确认身份、位置和是否误检。'})
        else:
            # At least one discovered non-overlapping region was omitted by top.
            candidate_limit_reached=True
    return {'schema_version':1,'image_width':W,'image_height':H,'coordinates':'[left, top, width, height] in source image pixels',
            'status':'candidates_only', 'candidate_limit_reached':candidate_limit_reached,
            'truncation_notice':('候选已截断：数量超过 top 上限，部分已发现的不重叠候选未输出；应考虑增加 top 或分区域/尺度搜索。' if candidate_limit_reached else '未发现超出 top 的不重叠候选；这不保证已找全。'),
            'limits':'仅边缘模板搜索，不能保证找全；曲面、遮挡、微小、畸变及相似背景可能漏检或误检。数值不是概率；全部候选待视觉核实。透明图片检测及标注预览使用中灰底，不修改原图。',
            'settings':{'min_width':min_w,'max_width':max_w,'scale_step':step,'angles':angles,'max_dimension':max_dim,'score_threshold':threshold,'top':top,'per_template':per_template},'rank_explanation':'rank_score = edge correlation multiplied by a small-template penalty; neither score is a probability.', 'regions':grouped}


def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--image',type=Path,required=True,help='Input image or already-rendered slide/page')
    p.add_argument('--logo','--svg',dest='svg',type=Path,action='append',required=True,help='User-supplied transparent SVG or PNG; repeat for each variant')
    p.add_argument('--roi',help='Optional search region left,top,width,height in original image pixels')
    p.add_argument('--min-width',type=int,default=30,help='Minimum visible logo width in input pixels (default 30)')
    p.add_argument('--max-width',type=int,default=320,help='Maximum visible logo width in input pixels (default 320)')
    p.add_argument('--scale-step',type=float,default=1.13,help='Geometric scale search step > 1 (default 1.13)')
    p.add_argument('--angles',default='-8,0,8',help='Comma-separated clockwise angle hypotheses, e.g. --angles=-8,0,8')
    p.add_argument('--min-score',type=float,default=.18,help='Uncalibrated edge correlation cutoff (default .18)')
    p.add_argument('--max-dim',type=int,default=1400,help='Downsample longest dimension for search only (default 1400)')
    p.add_argument('--top',type=int,default=60,help='Maximum grouped candidates (default 60)')
    p.add_argument('--per-template',type=int,default=5,help='Max local peaks per scale/angle/logo template (default 5)')
    p.add_argument('--output',type=Path,help='Create new JSON; default stdout')
    p.add_argument('--preview',type=Path,help='Create annotated PNG copy for review (never changes input)')
    a=p.parse_args(); angle_values=angles_arg(a.angles)
    if a.min_width<8 or a.max_width<a.min_width or a.max_width>4000: raise ValueError('width range must satisfy 8 <= min <= max <= 4000')
    if not math.isfinite(a.scale_step) or not 1.05<=a.scale_step<=2: raise ValueError('scale step must be in [1.05, 2]')
    if not math.isfinite(a.min_score) or not 0<=a.min_score<=1 or not 100<=a.max_dim<=5000 or not 1<=a.top<=200 or not 1<=a.per_template<=50: raise ValueError('invalid score, max dimension, top or per-template')
    for out in (a.output,a.preview):
        if out and out.exists(): raise ValueError(f'Output exists: {out}')
        if out and (not out.parent.is_dir() or not os.access(out.parent,os.W_OK)):
            raise ValueError(f'Output parent directory is missing or not writable: {out.parent}')
    if a.output and a.preview and a.output.resolve()==a.preview.resolve(): raise ValueError('JSON and PNG outputs must be different')
    if a.preview and a.preview.suffix.lower()!='.png': raise ValueError('Preview output must end in .png')
    image=read_image(a.image); svgs=[(s.resolve(),render_svg(s)) for s in a.svg]
    height,width=image.shape[:2]; region=[0,0,width,height]
    if a.roi is not None:
        try: region=[int(x) for x in a.roi.split(',')]
        except ValueError as exc: raise ValueError('ROI must be left,top,width,height integers') from exc
        if len(region)!=4: raise ValueError('ROI must be left,top,width,height integers')
        x,y,w,h=region
        if x<0 or y<0 or w<=0 or h<=0 or x+w>width or y+h>height: raise ValueError('ROI is outside image bounds')
    x,y,w,h=region
    result=detect(image[y:y+h,x:x+w],svgs,a.min_width,a.max_width,a.scale_step,angle_values,a.min_score,a.max_dim,a.per_template,a.top)
    for hit in result['regions']:
        hit['box'][0]+=x;hit['box'][1]+=y
    result['image_width']=width;result['image_height']=height;result['search_roi']=region
    result['input_image']=str(a.image.resolve()); data=json.dumps(result,ensure_ascii=False,indent=2)+'\n'
    payloads=[]
    if a.preview:
        canvas=image.copy()
        for r in result['regions']:
            x,y,w,h=r['box'];cv2.rectangle(canvas,(x,y),(x+w,y+h),(0,80,255),2)
            cv2.putText(canvas,r['id'],(x,max(15,y-5)),cv2.FONT_HERSHEY_SIMPLEX,.42,(0,80,255),1,cv2.LINE_AA)
        ok,encoded=cv2.imencode('.png',canvas)
        if not ok: raise ValueError('Cannot encode preview')
        payloads.append((a.preview,encoded.tobytes()))
    if a.output: payloads.append((a.output,data.encode('utf8')))
    created=[]
    try:
        for name,content in payloads:
            with name.open('xb') as f:
                st=os.fstat(f.fileno());created.append((name,st.st_dev,st.st_ino))
                f.write(content)
    except BaseException:
        # Roll back only paths this invocation created, never files that were
        # already present or replaced by another process in the meantime.
        for name,dev,ino in reversed(created):
            try:
                st=name.stat()
                if (st.st_dev,st.st_ino)==(dev,ino):name.unlink()
            except OSError: pass
        raise
    if result['candidate_limit_reached']: print(f"Warning: {result['truncation_notice']}",file=sys.stderr)
    if a.output: print(f'Created {a.output}; {len(result["regions"])} candidate regions, all require visual review.')
    else: print(data,end='')

if __name__=='__main__':
    try: main()
    except (OSError,ValueError,cv2.error) as exc:
        print(f'Error: {exc}',file=sys.stderr);sys.exit(2)

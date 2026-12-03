#!/usr/bin/env python3
"""Conservative two-stage local planar repair; every result requires visual review.

Dependencies: Pillow, numpy, OpenCV, Node.js + sharp. This tool does not detect
logos, decide whether a mask covers old glow, infer perspective, or certify visual
quality. Its explicit review flags represent the operator's stated inspection,
not automatic approval or a request for the user's separate approval.

1. `mask`: create a colour-threshold mask CANDIDATE and red-overlay preview.
2. Inspect/edit that mask, then `clean --mask-reviewed --flat-scene` produces a
   clean intermediate, accepted mask, close-up and provenance in a new folder.
3. Inspect the clean image; `compose --clean-reviewed --geometry-reviewed` uses
   a user-supplied transparent single-colour SVG/PNG and a measured planar quadrilateral. It produces a
   candidate result and before/clean/after review evidence in another new folder.

All rectangles are image pixels [left, top, right, bottom), and quadrilaterals
are [[top-left],[top-right],[bottom-right],[bottom-left]]. No input is overwritten.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

try:
    import cv2
    import numpy as np
    from PIL import Image, ImageCms, ImageDraw
except ImportError as exc:
    sys.exit(f'需要 Pillow、numpy 和 OpenCV：{exc}')

NODE_SCRIPT = r'''
const path = require('path'), os=require('os'); let sharp;
try {sharp=require('sharp')} catch(e) {
  sharp=require(path.join(process.env.LOGO_SKILL_NODE_MODULES || path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'),'sharp'));
}
sharp(process.argv[1], {density: 144, limitInputPixels: 100000000}).resize({width:1600}).png().toBuffer().then(b=>process.stdout.write(b)).catch(e=>{console.error(e.message);process.exitCode=2;});
'''

class RepairError(ValueError):
    pass

def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def unsupported_png_color_chunks(path):
    """Find colour declarations even when the installed Pillow ignores cICP."""
    wanted={b'gAMA',b'cHRM',b'sRGB',b'cICP'}
    found=[]
    with open(path,'rb') as f:
        if f.read(8) != b'\x89PNG\r\n\x1a\n':
            raise RepairError('PNG 签名无效')
        size=os.fstat(f.fileno()).st_size
        while f.tell() < size:
            header=f.read(8)
            if len(header)!=8: raise RepairError('PNG 数据块截断')
            length,kind=struct.unpack('>I4s',header)
            if f.tell()+length+4>size: raise RepairError('PNG 数据块长度无效')
            if kind in wanted: found.append(kind.decode('ascii'))
            f.seek(length+4,os.SEEK_CUR)
            if kind==b'IEND': break
    return found

def picture(path, with_metadata=False):
    try:
        with Image.open(path) as im:
            if getattr(im, 'n_frames', 1) != 1:
                raise RepairError('不支持多帧/动态图片；请提供单帧副本')
            if im.mode not in ('RGB', 'RGBA'):
                raise RepairError(f'不支持图片色彩模式 {im.mode}；请先提供正确转换为 RGB/RGBA 的副本')
            orientation = im.getexif().get(274, 1)
            if orientation != 1:
                raise RepairError(f'图片 EXIF 方向为 {orientation}，显示坐标与原始像素可能不一致；请先生成正确方向的副本')
            unsupported = ([k for k in ('gamma', 'chromaticity', 'srgb', 'cicp') if k in im.info]
                           + (unsupported_png_color_chunks(path) if im.format=='PNG' else []))
            if unsupported:
                raise RepairError(f'暂不支持保留色彩标记 {unsupported}；请先正确转换为带 RGB ICC 的副本')
            icc = im.info.get('icc_profile')
            if icc:
                try:
                    profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
                    if profile.profile.xcolor_space.strip() != 'RGB':
                        raise RepairError('ICC 配置不是 RGB 色彩空间，不支持安全修复')
                except RepairError:
                    raise
                except Exception as exc:
                    raise RepairError(f'ICC 色彩配置无法读取：{exc}') from exc
            dpi = im.info.get('dpi')
            if dpi is not None and (not isinstance(dpi, tuple) or len(dpi) != 2 or any(not isinstance(v, (int, float)) or not np.isfinite(v) or v <= 0 for v in dpi)):
                raise RepairError('图片 DPI 元数据无法可靠保留')
            exif = im.info.get('exif')
            if exif and not isinstance(exif, bytes):
                raise RepairError('图片 EXIF 元数据无法可靠保留')
            extras = sorted(set(im.info) - {'icc_profile', 'dpi', 'exif'})
            im.load()
            arr = np.asarray(im.convert('RGBA')).copy()
            metadata = {'icc_profile': icc, 'dpi': dpi, 'exif': exif, 'other_metadata_not_preserved': extras}
            return (arr, metadata) if with_metadata else arr
    except (OSError, ValueError) as exc:
        if isinstance(exc, RepairError):
            raise
        raise RepairError(f'无法读取图片 {path}: {exc}') from exc

def save_png(image, path, metadata):
    kwargs = {}
    for key in ('icc_profile', 'dpi', 'exif'):
        if metadata.get(key):
            kwargs[key] = metadata[key]
    image.save(path, format='PNG', **kwargs)

def region(text, width, height):
    try:
        r = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RepairError('区域必须为 [left,top,right,bottom] JSON') from exc
    if not isinstance(r, list) or len(r) != 4 or any(type(x) is not int for x in r):
        raise RepairError('区域应包含四个整数')
    x0,y0,x1,y1 = r
    if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height and x1-x0 >= 20 and y1-y0 >= 10):
        raise RepairError('区域越界或小于 20×10 像素，不能可靠修复')
    return r

def hexcolor(s):
    s = s.lstrip('#')
    if len(s) != 6 or any(x not in '0123456789abcdefABCDEF' for x in s):
        raise RepairError('颜色须为 6 位 RGB，例如 FFFFFF 或 #F1D0A1')
    return tuple(int(s[i:i+2], 16) for i in (0,2,4))

def selected_color(color, sample_text, img, rect):
    if color is not None:
        return hexcolor(color), {'method':'explicit_rgb'}
    try: pts=json.loads(sample_text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise RepairError('取色点须为 [x,y] 或 [[x,y],...] JSON') from exc
    if isinstance(pts,list) and len(pts)==2 and all(type(v) is int for v in pts): pts=[pts]
    if not isinstance(pts,list) or not pts or len(pts)>50:
        raise RepairError('请提供 1–50 个明确的取色点')
    x0,y0,x1,y1=rect;pixels=[]
    for p in pts:
        if not isinstance(p,list) or len(p)!=2 or any(type(v) is not int for v in p):
            raise RepairError('每个取色点须为整数 [x,y]')
        x,y=p
        if not (x0<=x<x1 and y0<=y<y1) or img[y,x,3]!=255:
            raise RepairError('取色点须位于审阅区域内且完全不透明')
        pixels.append(img[y,x,:3])
    median=np.rint(np.median(np.array(pixels),axis=0)).astype('uint8')
    return tuple(int(x) for x in median), {'method':'sample_from_original','points':pts}

def newdir(path):
    p = Path(path)
    try:
        p.mkdir(parents=False, exist_ok=False)
    except FileExistsError as exc:
        raise RepairError(f'输出目录已存在，请选新目录：{p}') from exc
    except OSError as exc:
        raise RepairError(f'无法创建输出目录：{exc}') from exc
    return p

def evidence(path, region_box, panels, metadata):
    x0,y0,x1,y1 = region_box
    pad = 16
    x0=max(0,x0-pad);y0=max(0,y0-pad);x1=min(panels[0][1].width,x1+pad);y1=min(panels[0][1].height,y1+pad)
    crops = [(name, im.crop((x0,y0,x1,y1))) for name,im in panels]
    scale = min(3.0, 1000/max(x1-x0,y1-y0))
    cw=max(1,round((x1-x0)*scale));ch=max(1,round((y1-y0)*scale))
    sheet=Image.new('RGB',(cw*len(crops),ch+26),'white');d=ImageDraw.Draw(sheet)
    for i,(name,im) in enumerate(crops):
        d.text((i*cw+4,5),name,fill='black')
        sheet.paste(im.convert('RGB').resize((cw,ch),Image.Resampling.NEAREST),(i*cw,26))
    save_png(sheet, path, metadata)

def checkmask(mask, shape, rect):
    if mask.shape != shape:
        raise RepairError('蒙版尺寸与图片不同')
    mask = np.asarray(mask > 0, dtype=np.uint8)
    x0,y0,x1,y1=rect
    outside=mask.copy();outside[y0:y1,x0:x1]=0
    if outside.any():
        raise RepairError('蒙版包含区域框外像素，请重新审查范围')
    area=int(mask.sum());ratio=area/((x1-x0)*(y1-y0))
    if area < 8 or ratio > 0.70:
        raise RepairError('蒙版过小或覆盖区域过大，无法安全判定')
    return mask, area, ratio

def opaque_region(img, rect):
    x0,y0,x1,y1=rect
    if np.any(img[y0:y1,x0:x1,3] != 255):
        raise RepairError('修复区域有透明/半透明像素，需单独处理')

def bg_variation(img, mask, rect):
    # Simple conservative screen for non-planar texture; not a quality guarantee.
    x0,y0,x1,y1=rect
    vals=img[y0:y1,x0:x1,:3];good=mask[y0:y1,x0:x1]==0
    yy,xx=np.nonzero(good)
    if len(xx)<50:
        raise RepairError('可用于估计背景的区域不足')
    if len(xx)>25000:
        stride=(len(xx)+24999)//25000;xx=xx[::stride];yy=yy[::stride]
    X=np.column_stack((xx,yy,np.ones(len(xx))))
    sample=vals[yy,xx,:].astype(np.float64)
    fitted=X@np.linalg.lstsq(X,sample,rcond=None)[0]
    deviation=np.max(np.abs(sample-fitted),axis=1)
    return float(np.percentile(deviation,90))

def mask_command(a):
    img,metadata=picture(a.image,with_metadata=True);h,w=img.shape[:2];r=region(a.region,w,h);opaque_region(img,r)
    if not 1<=a.tolerance<=100 or not 0<=a.expand<=12:
        raise RepairError('tolerance 须为 1–100，expand 须为 0–12')
    value,selection=selected_color(a.color,a.color_sample,img,r);col=np.array(value,dtype=np.float32);x0,y0,x1,y1=r
    roi=img[y0:y1,x0:x1,:3].astype(np.float32)
    dist=np.sqrt(np.sum((roi-col)**2,axis=2));raw=np.uint8(dist<=a.tolerance)
    if a.expand:
        raw=cv2.dilate(raw,np.ones((2*a.expand+1,2*a.expand+1),np.uint8))
    full=np.zeros((h,w),np.uint8);full[y0:y1,x0:x1]=raw
    _,area,ratio=checkmask(full,(h,w),r)
    out=newdir(a.out);Image.fromarray(full*255).save(out/'candidate-mask.png')
    orig=Image.fromarray(img);arr=img.copy();sel=full>0
    arr[sel,:3]=np.rint(arr[sel,:3]*.35+np.array([255,32,32])*.65).astype('uint8')
    evidence(out/'mask-review.png',r,[('ORIGINAL',orig),('MASK CANDIDATE',Image.fromarray(arr))],metadata)
    (out/'mask-info.json').write_text(json.dumps({'status':'needs_review','image':str(Path(a.image).resolve()),'image_sha256':sha(a.image),'region':r,'color_rgb':value,'color_selection':selection,'tolerance':a.tolerance,'expand':a.expand,'mask_pixels':area,'mask_fraction':ratio,'note':'候选阈值不保证包含旧字阴影或光晕；必须目视审核并可修改蒙版。'},ensure_ascii=False,indent=2),encoding='utf8')
    print('候选蒙版已生成，状态为待核；目视检查、必要时修改后才可继续清除。')

def clean_command(a):
    if not a.mask_reviewed or not a.flat_scene:
        raise RepairError('必须先实际审阅蒙版并确认平面简单背景：提供 --mask-reviewed 和 --flat-scene')
    img,metadata=picture(a.image,with_metadata=True);h,w=img.shape[:2];r=region(a.region,w,h);opaque_region(img,r)
    with Image.open(a.mask) as m:
        if m.getexif().get(274, 1) != 1: raise RepairError('蒙版 EXIF 方向不是 1，请先生成正确方向的蒙版')
        if m.size != (w,h): raise RepairError('蒙版尺寸与图片不同')
        if m.convert('RGBA').getchannel('A').getextrema() != (255,255):
            raise RepairError('蒙版包含透明/半透明像素，不能安全按亮度解释；请提供完全不透明的灰度蒙版')
        mask,area,ratio=checkmask(np.asarray(m.convert('L')),(h,w),r)
    if not 1<=a.radius<=8: raise RepairError('修补半径须在 1–8 像素')
    variation=bg_variation(img,mask,r)
    if variation>20:
        raise RepairError(f'周边背景复杂度过高（{variation:.1f}），请保留原图并人工处理')
    # RGB inpainting works channelwise; alpha is preserved and pixels outside
    # the explicitly reviewed mask remain byte-identical.
    rgb=cv2.inpaint(img[:,:,:3],mask*255,a.radius,cv2.INPAINT_TELEA)
    clean=img.copy();clean[:,:,:3]=rgb
    out=newdir(a.out);save_png(Image.fromarray(img),out/'original.png',metadata);Image.fromarray(mask*255).save(out/'accepted-mask.png');save_png(Image.fromarray(clean),out/'clean.png',metadata)
    evidence(out/'clean-review.png',r,[('BEFORE',Image.fromarray(img)),('CLEAN - REVIEW',Image.fromarray(clean))],metadata)
    data={'status':'needs_clean_visual_review','region':r,'input':str(Path(a.image).resolve()),'input_sha256':sha(a.image),'original_png_sha256':sha(out/'original.png'),'mask_sha256':sha(out/'accepted-mask.png'),'clean_sha256':sha(out/'clean.png'),'icc_sha256':hashlib.sha256(metadata['icc_profile']).hexdigest() if metadata['icc_profile'] else None,'other_metadata_not_preserved':metadata['other_metadata_not_preserved'],'mask_pixels':area,'mask_fraction':ratio,'background_residual_p90':variation,'operator_assertions':{'mask_reviewed':True,'flat_scene':True},'note':'执行者声明不能证明检查已完成；阈值与平面检查不能证明旧阴影/光晕已去除，也不能证明底纹自然；必须查看底图。其他未保留的元数据见 other_metadata_not_preserved。'}
    (out/'prepare.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    print('去字底图已生成；状态为待视觉复核。检查光晕、纹理与邻近内容后再合成。')

def quad_parse(text, rect):
    try: q=json.loads(text)
    except json.JSONDecodeError as exc: raise RepairError('quad 需为四个 [x,y] 点的 JSON') from exc
    if not isinstance(q,list) or len(q)!=4 or any(not isinstance(p,list) or len(p)!=2 or any(type(v) not in (int,float) or not np.isfinite(v) for v in p) for p in q):
        raise RepairError('quad 必须依次包含左上、右上、右下、左下四个数值点')
    arr=np.array(q,dtype=np.float32);x0,y0,x1,y1=rect
    if any(not(x0<=x<=x1-1 and y0<=y<=y1-1) for x,y in arr): raise RepairError('quad 须完全位于审阅区域内')
    if not cv2.isContourConvex(arr.reshape(-1,1,2)) or cv2.contourArea(arr)<80: raise RepairError('quad 必须为足够大的凸四边形')
    if arr[0,0]>=arr[1,0] or arr[3,0]>=arr[2,0] or arr[0,1]>=arr[3,1] or arr[1,1]>=arr[2,1]: raise RepairError('quad 顺序须为左上、右上、右下、左下')
    return arr

def render_svg(svg):
    # Only a user-selected, transparent, single-colour master can be safely
    # recoloured by this alpha-only compositor. Multicolour art must not be
    # silently flattened into a single colour.
    p=Path(svg).expanduser().resolve()
    if not p.is_file() or p.suffix.lower() not in ('.svg','.png'):
        raise RepairError('须提供用户指定的透明 SVG 或 PNG 原稿')
    if p.suffix.lower()=='.svg':
        node=shutil.which('node') or str(Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node')
        try: result=subprocess.run([node,'-e',NODE_SCRIPT,str(p)],capture_output=True,check=True,timeout=30)
        except (OSError,subprocess.CalledProcessError,subprocess.TimeoutExpired) as exc: raise RepairError(f'SVG 渲染失败，请检查 Node 和 sharp: {exc}') from exc
        with Image.open(io.BytesIO(result.stdout)) as im: arr=np.asarray(im.convert('RGBA')).copy()
    else:
        with Image.open(p) as im:
            if im.getexif().get(274,1)!=1: raise RepairError('Logo 原稿 EXIF 方向不是 1')
            if getattr(im,'n_frames',1)!=1 or ('A' not in im.getbands() and 'transparency' not in im.info): raise RepairError('PNG 原稿需为单帧且含透明信息')
            arr=np.asarray(im.convert('RGBA')).copy()
    alpha=arr[:,:,3]
    if not np.any(alpha<10): raise RepairError('原稿无透明背景，不能自动区分 Logo 与底色')
    ink=alpha>200
    if np.count_nonzero(ink)<8: raise RepairError('原稿无足够可见内容')
    pixels=arr[alpha>5,:3].astype('float32'); med=np.median(pixels,axis=0)
    # Rasterisers unpremultiply rounded antialiased edge pixels, so the
    # allowed rounding error grows as alpha approaches zero. Check all visible
    # pixels, including translucent artwork, rather than ignoring them.
    tolerance=3.0+512.0/alpha[alpha>5].astype('float32')
    if np.any(np.abs(pixels-med)>tolerance[:,None]): raise RepairError('原稿含多色或渐变，本单色工具不能安全重染')
    yy,xx=np.nonzero(alpha>0)
    return arr[yy.min():yy.max()+1,xx.min():xx.max()+1],p

def compose_command(a):
    if not a.monochrome_reviewed: raise RepairError('必须确认原稿为单色且允许匹配目标色：提供 --monochrome-reviewed')
    if not a.clean_reviewed or not a.geometry_reviewed:
        raise RepairError('必须实际查看去字底图并核实标识、平面与四角：提供 --clean-reviewed 和 --geometry-reviewed')
    p=Path(a.prepared);metadata=json.loads((p/'prepare.json').read_text(encoding='utf8'))
    if metadata.get('status')!='needs_clean_visual_review': raise RepairError('不是本工具的去字阶段输出')
    for name,key in [('original.png','original_png_sha256'),('accepted-mask.png','mask_sha256'),('clean.png','clean_sha256')]:
        if sha(p/name)!=metadata.get(key): raise RepairError(f'{name} 已变化，请重新进行去字阶段')
    old,original_meta=picture(p/'original.png',with_metadata=True); clean,clean_meta=picture(p/'clean.png',with_metadata=True);h,w=clean.shape[:2];r=region(json.dumps(metadata['region']),w,h)
    if original_meta['icc_profile'] != clean_meta['icc_profile'] or (hashlib.sha256(clean_meta['icc_profile']).hexdigest() if clean_meta['icc_profile'] else None) != metadata.get('icc_sha256'):
        raise RepairError('去字前后的 ICC 配置不一致，停止合成')
    q=quad_parse(a.quad,r); col,selection=selected_color(a.color,a.color_sample,old,r); art,svg=render_svg(a.svg)
    # Reject severely distorted quadrilaterals relative to original SVG; this
    # guard is conservative and does not prove perspective is physically correct.
    sidew=(np.linalg.norm(q[1]-q[0])+np.linalg.norm(q[2]-q[3]))/2
    sideh=(np.linalg.norm(q[3]-q[0])+np.linalg.norm(q[2]-q[1]))/2
    shape_ratio=(sidew/sideh)/(art.shape[1]/art.shape[0])
    if not .45<=shape_ratio<=1.8: raise RepairError(f'目标四角会严重拉伸原稿（比例 {shape_ratio:.2f}），请检查透视和范围')
    src=np.array([[0,0],[art.shape[1]-1,0],[art.shape[1]-1,art.shape[0]-1],[0,art.shape[0]-1]],dtype=np.float32)
    M=cv2.getPerspectiveTransform(src,q)
    # Warp alpha only, and tint it after interpolation to avoid dark fringes.
    alpha=cv2.warpPerspective(art[:,:,3],M,(w,h),flags=cv2.INTER_LINEAR).astype(np.float32)/255
    factor=alpha[:,:,None];outimg=clean.copy();outimg[:,:,:3]=np.rint(clean[:,:,:3]*(1-factor)+np.array(col,dtype=float)*factor).clip(0,255).astype('uint8')
    out=newdir(a.out);save_png(Image.fromarray(outimg),out/'result.png',clean_meta)
    evidence(out/'final-review.png',r,[('BEFORE',Image.fromarray(old)),('CLEAN',Image.fromarray(clean)),('RESULT - REVIEW',Image.fromarray(outimg))],clean_meta)
    (out/'result.json').write_text(json.dumps({'status':'needs_final_visual_review','prepared':str(p.resolve()),'logo_master':str(svg),'logo_sha256':sha(svg),'quad':q.tolist(),'color_rgb':col,'color_selection':selection,'other_metadata_not_preserved':metadata.get('other_metadata_not_preserved',[]),'operator_assertions':{'clean_reviewed':True,'geometry_reviewed':True},'note':'执行者声明不能证明检查已完成；仅平面候选结果，位置、光照、残影及四角贴合必须实际查看后决定是否使用。未保留的其他元数据见 other_metadata_not_preserved。'},ensure_ascii=False,indent=2),encoding='utf8')
    print('已生成候选结果和前/底图/后对照；状态为待视觉复核，不代表修复合格。')

def main():
    ap=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    s=ap.add_subparsers(dest='command',required=True)
    def shared(p):
        p.add_argument('--image',required=True,help='原始图片（不覆盖）');p.add_argument('--region',required=True,help='[左,上,右,下] JSON，包含旧字及其光晕');p.add_argument('--out',required=True,help='不存在的新输出目录')
    m=s.add_parser('mask',help='生成待复核的颜色阈值蒙版候选');shared(m);mc=m.add_mutually_exclusive_group(required=True);mc.add_argument('--color',help='旧字色 RGB 十六进制');mc.add_argument('--color-sample',help='原图取色点 [x,y] 或 [[x,y],...] JSON，取各通道中位数');m.add_argument('--tolerance',type=int,default=35);m.add_argument('--expand',type=int,default=2);m.set_defaults(func=mask_command)
    c=s.add_parser('clean',help='审阅蒙版后生成去字底图');shared(c);c.add_argument('--mask',required=True,help='与原图同尺寸、非零表示需要去除的 PNG 蒙版');c.add_argument('--radius',type=int,default=3);c.add_argument('--mask-reviewed',action='store_true');c.add_argument('--flat-scene',action='store_true');c.set_defaults(func=clean_command)
    k=s.add_parser('compose',help='审阅去字底图后合成透明单色 SVG/PNG');k.add_argument('--prepared',required=True);k.add_argument('--logo','--svg',dest='svg',required=True);k.add_argument('--monochrome-reviewed',action='store_true',help='确认单色原稿适合按原图颜色统一重染');k.add_argument('--quad',required=True,help='[[左上x,y],[右上x,y],[右下x,y],[左下x,y]] JSON');kc=k.add_mutually_exclusive_group(required=True);kc.add_argument('--color',help='目标字色 RGB 十六进制');kc.add_argument('--color-sample',help='原图取色点 [x,y] 或 [[x,y],...] JSON，取各通道中位数');k.add_argument('--out',required=True);k.add_argument('--clean-reviewed',action='store_true');k.add_argument('--geometry-reviewed',action='store_true');k.set_defaults(func=compose_command)
    a=ap.parse_args()
    try:a.func(a)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f'未生成合格结果：{exc}',file=sys.stderr);return 2
    return 0

if __name__=='__main__':raise SystemExit(main())

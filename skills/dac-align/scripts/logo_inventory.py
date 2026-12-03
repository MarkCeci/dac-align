#!/usr/bin/env python3
"""Read-only resource inventory for images, PPTX and PDF; not a logo detector.

PPT object positions are native EMU in each object's local coordinate system.
Grouped objects include their parent group transforms: do not treat their local
position as a slide position. Layout/master objects are listed as inherited
candidates; actual visibility/cropping requires rendering each page.
PDF image placements are PyMuPDF coordinates and require visual verification.

Dependencies: Pillow (images and embedded media sizes); PyMuPDF/fitz (PDF).
PPTX structural parsing uses only the standard library. No external resources
are fetched. Output may go to stdout or a new JSON file; inputs are never edited.
"""
from __future__ import annotations
import argparse
import io
import json
import posixpath
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from zipfile import BadZipFile, ZipFile

P = '{http://schemas.openxmlformats.org/presentationml/2006/main}'
A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
PR = '{http://schemas.openxmlformats.org/package/2006/relationships}'
IMAGE_EXTENSIONS = {'.png','.jpg','.jpeg','.webp','.tif','.tiff','.bmp','.gif'}
SUPPORTED = IMAGE_EXTENSIONS | {'.pptx','.pdf'}

class InventoryError(Exception):
    pass

def pil_module():
    try:
        from PIL import Image
        return Image
    except ImportError as exc:
        raise InventoryError('Pillow is required for raster dimensions; select a Python environment with Pillow.') from exc

def picture_info(source):
    Image = pil_module()
    try:
        with Image.open(source) as im:
            return {'width_px': im.width, 'height_px': im.height,
                    'format': im.format, 'mode': im.mode,
                    'frames': getattr(im, 'n_frames', 1),
                    'exif_orientation': im.getexif().get(274),
                    'coordinates': 'stored_pixels_before_exif_rotation'}
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise InventoryError(f'Cannot read image: {exc}') from exc

def relationship_file(part):
    return posixpath.join(posixpath.dirname(part), '_rels', posixpath.basename(part) + '.rels')

def resolve_target(part, target):
    if target.startswith('/'):
        return posixpath.normpath(target.lstrip('/'))
    return posixpath.normpath(posixpath.join(posixpath.dirname(part), target))

def read_rels(z, part):
    name = relationship_file(part)
    if name not in z.namelist():
        return {}
    root = ET.fromstring(z.read(name))
    result = {}
    for e in root.findall(PR + 'Relationship'):
        target, mode = e.get('Target', ''), e.get('TargetMode', '')
        result[e.get('Id')] = {'type': e.get('Type', ''), 'external': mode.lower() == 'external',
                              'target': target if mode.lower() == 'external' else resolve_target(part, target)}
    return result

def first_transform(node):
    for q in (P+'spPr',P+'grpSpPr',P+'xfrm'):
        parent = node.find(q)
        if parent is None:
            continue
        x = parent if q == P+'xfrm' else parent.find(A+'xfrm')
        if x is None:
            continue
        transform = {'rotation_60000deg': int(x.get('rot', '0')), 'flip_h': x.get('flipH') in ('1','true'),
                     'flip_v': x.get('flipV') in ('1','true')}
        for tag in ('off','ext','chOff','chExt'):
            item = x.find(A+tag)
            if item is not None:
                transform[tag] = {k: int(v) for k,v in item.attrib.items()}
        return transform
    return None

def direct_nvpr(node):
    # Restrict to the object's own nonvisual properties, not nested descendants.
    for nv in (P+'nvPicPr',P+'nvSpPr',P+'nvGrpSpPr',P+'nvGraphicFramePr',P+'nvCxnSpPr',P+'nvContentPartPr'):
        c = node.find(nv+'/'+P+'cNvPr')
        if c is not None:
            return {'id':c.get('id'), 'name':c.get('name',''), 'hidden':c.get('hidden') in ('1','true')}
    return {'id':None,'name':'','hidden':None}

def media_dimensions(z, target):
    if target not in z.namelist():
        return {'error':'target_not_present'}
    ext = Path(target).suffix.lower()
    if ext not in IMAGE_EXTENSIONS:
        return {'status':'not_raster_or_format_not_inspected', 'extension':ext}
    try:
        return picture_info(io.BytesIO(z.read(target)))
    except InventoryError as exc:
        return {'error':str(exc)}

def object_tree(z, part, root, rels):
    result = []
    tree = root.find('.//'+P+'spTree')
    if tree is None:
        return result
    types = {P+'pic':'picture',P+'sp':'shape',P+'grpSp':'group',P+'graphicFrame':'graphic_frame',
             P+'cxnSp':'connector',P+'contentPart':'content_part'}
    def walk(parent, groups):
        for el in parent:
            kind = types.get(el.tag)
            if not kind:
                continue
            obj = {'kind':kind, **direct_nvpr(el), 'part':part, 'local_transform_emu':first_transform(el),
                   'parent_groups':groups.copy(), 'visibility':'not_resolved_render_required'}
            if kind == 'shape':
                obj['has_text'] = el.find('.//'+A+'t') is not None
            if kind in ('picture','shape'):
                # Find raster fills in own shape/picture, including shape fill pictures.
                fills=[]
                # Office SVG pictures commonly embed an SVG extension beside a
                # raster fallback; record both rather than silently missing SVG.
                blips = [e for e in el.iter() if e.tag == A+'blip' or e.tag.rsplit('}',1)[-1] == 'svgBlip']
                for blip in blips:
                    rid=blip.get(R+'embed') or blip.get(R+'link')
                    rel=rels.get(rid)
                    if not rel:
                        fills.append({'relationship_id':rid,'error':'unresolved_relationship'});continue
                    fill={'relationship_id':rid,'target':rel['target'],'external':rel['external'],
                          'role':'svg_alternative' if blip.tag.rsplit('}',1)[-1]=='svgBlip' else 'blip'}
                    if not rel['external'] and rel['type'].endswith('/image'):
                        fill['media']=media_dimensions(z,rel['target'])
                    fills.append(fill)
                obj['images']=fills
                crop=el.find('.//'+A+'srcRect')
                if crop is not None:
                    obj['crop_1000th_percent']={k:int(crop.get(k,'0')) for k in ('l','t','r','b')}
            result.append(obj)
            if kind == 'group':
                walk(el, groups+[{'id':obj['id'],'name':obj['name'],'local_transform_emu':obj['local_transform_emu']}])
    walk(tree, [])
    return result

def part_details(z, part):
    if part not in z.namelist():
        return {'part':part,'error':'part_not_present','objects':[]}
    root=ET.fromstring(z.read(part));rels=read_rels(z,part)
    backgrounds=[]
    for e in root.findall('.//'+P+'bg//'+A+'blip'):
        rid=e.get(R+'embed') or e.get(R+'link');rel=rels.get(rid)
        if not rel:
            backgrounds.append({'relationship_id':rid,'error':'unresolved_relationship'})
        else:
            data={'relationship_id':rid,**rel}
            if not rel['external'] and rel['target'] not in z.namelist(): data['error']='target_not_present'
            backgrounds.append(data)
    return {'part':part,'objects':object_tree(z,part,root,rels),
            'background_images': backgrounds,
            'slide_show':root.get('show','1') not in ('0','false')}

def image_warnings(detail, page, origin):
    warnings=[]
    for obj in detail.get('objects',[]):
        for image in obj.get('images',[]):
            problem=image.get('error') or image.get('media',{}).get('error')
            if problem:
                warnings.append(f'Slide {page}: {origin} object {obj.get("name")} image relationship or media error: {problem}')
    for image in detail.get('background_images',[]):
        if image.get('error'):
            warnings.append(f'Slide {page}: {origin} background image relationship or media error: {image["error"]}')
    return warnings

def rel_by_kind(rels, name):
    return next((r['target'] for r in rels.values() if not r['external'] and r['type'].endswith('/'+name)), None)

def add_uses(uses, page, origin, detail):
    for obj in detail.get('objects',[]):
        for im in obj.get('images',[]):
            if im.get('target') and not im.get('external'):
                uses[im['target']].append({'page':page,'origin':origin,'object_id':obj['id'],'object_name':obj['name'],
                                           'grouped':bool(obj['parent_groups']),'crop_1000th_percent':obj.get('crop_1000th_percent'),
                                           'visibility':'not_resolved_render_required'})
    for im in detail.get('background_images',[]):
        if im.get('target') and not im.get('external'):
            uses[im['target']].append({'page':page,'origin':origin,'role':'background','visibility':'not_resolved_render_required'})

def inventory_pptx(path):
    try:
        with ZipFile(path) as z:
            pres='ppt/presentation.xml';root=ET.fromstring(z.read(pres));rels=read_rels(z,pres)
            size=root.find(P+'sldSz');slides=root.find(P+'sldIdLst')
            if slides is None: raise InventoryError('PPTX presentation contains no slide list.')
            pages=[];uses=defaultdict(list);part_cache={};warnings=[]
            def cached(part):
                if part not in part_cache: part_cache[part]=part_details(z,part)
                return part_cache[part]
            for index,sid in enumerate(slides,1):
                rid=sid.get(R+'id'); relation=rels.get(rid)
                if not relation or relation['external']: raise InventoryError(f'Slide {index} has an unresolved relationship: {rid}')
                part=relation['target']; details=cached(part)
                if details.get('error'):
                    raise InventoryError(f'Slide {index} references missing slide part: {part}')
                slide_rels=read_rels(z,part)
                layout=rel_by_kind(slide_rels,'slideLayout')
                page_warnings=image_warnings(details,index,'slide')
                if not layout:
                    page_warnings.append(f'Slide {index}: missing slideLayout relationship.')
                elif layout not in z.namelist():
                    page_warnings.append(f'Slide {index}: referenced layout part is missing: {layout}')
                master=rel_by_kind(read_rels(z,layout),'slideMaster') if layout and layout in z.namelist() else None
                if layout and layout in z.namelist() and not master:
                    page_warnings.append(f'Slide {index}: layout has no slideMaster relationship: {layout}')
                elif master and master not in z.namelist():
                    page_warnings.append(f'Slide {index}: referenced master part is missing: {master}')
                page={'page':index,'slide_id':sid.get('id'),'slide_part':part,'hidden':not details.get('slide_show',True),
                      'slide_objects':details['objects'],'slide_background_images':details.get('background_images',[]),
                      'layout_part':layout,'master_part':master,'inherited_candidates':[], 'warnings':page_warnings}
                add_uses(uses,index,'slide',details)
                for part2,origin in ((layout,'layout'),(master,'master')):
                    if part2:
                        inherited=cached(part2);page['inherited_candidates'].append({'origin':origin,**inherited});add_uses(uses,index,origin,inherited)
                        page_warnings.extend(image_warnings(inherited,index,origin))
                warnings.extend(page_warnings)
                pages.append(page)
            shared=[{'target':target,'use_count':len(u),'pages':sorted({x['page'] for x in u}),'uses':u}
                    for target,u in sorted(uses.items()) if len(u)>1]
            allmedia=[{'target':n,'size_bytes':z.getinfo(n).file_size,'dimensions':media_dimensions(z,n)}
                      for n in z.namelist() if n.startswith('ppt/media/') and not n.endswith('/')]
            for media in allmedia:
                error=media['dimensions'].get('error')
                if error:
                    warnings.append(f'Media {media["target"]} could not be fully inspected: {error}')
            return {'type':'pptx','page_count':len(pages),'slide_size_emu':dict(size.attrib) if size is not None else None,
                    'pages':pages,'shared_media':shared,'media':allmedia,
                    'incomplete':bool(warnings),'warnings':warnings,
                    'notes':['Object coordinates are local EMU; parent transforms are listed but not composed.',
                             'Layout/master objects are inherited candidates: actual visibility, cropping and overlap require per-page rendering.',
                             'No visual logo detection or OCR is performed.']}
    except (BadZipFile, KeyError, ET.ParseError, ValueError) as exc:
        raise InventoryError(f'Cannot inspect PPTX: {exc}') from exc

def inventory_pdf(path):
    try:
        import fitz
    except ImportError as exc:
        raise InventoryError('PyMuPDF (fitz) is required to inspect PDF; choose a Python environment with PyMuPDF.') from exc
    try:
        with fitz.open(path) as doc:
            if doc.needs_pass:
                raise InventoryError('PDF is encrypted and requires a password; no password has been requested or used.')
            pages=[]; alluses=defaultdict(list)
            for index,p in enumerate(doc,1):
                imgs=[]; seen_xrefs=set()
                for item in p.get_images(full=True):
                    xref,smask,w,h,bpc,colorspace,*_=item
                    if xref and xref in seen_xrefs:
                        continue
                    if xref:
                        seen_xrefs.add(xref)
                    placements=p.get_image_rects(xref,transform=True) if xref else []
                    positions=[{'rect':list(rect), 'transform':list(matrix)} for rect,matrix in placements]
                    ref={'kind':'xref_resource','xref':xref,'smask':smask,'width_px':w,'height_px':h,'bits_per_component':bpc,
                         'colorspace':colorspace,'placements':positions}
                    imgs.append(ref)
                    for place in positions: alluses[str(xref)].append({'page':index,**place})
                # get_images() only lists XObject resources and misses inline
                # BI/ID/EI images. get_image_info also finds displayed inline
                # images, but xref 0 may also mean an unresolved resource, so
                # do not claim every such image is definitively inline.
                for info in p.get_image_info(xrefs=True):
                    if info.get('xref', 0):
                        continue
                    imgs.append({'kind':'inline_or_unresolved_xref','xref':0,'width_px':info.get('width'),
                                 'height_px':info.get('height'),'bits_per_component':info.get('bpc'),
                                 'colorspace':info.get('colorspace'),
                                 'placements':[{'rect':list(info['bbox']),'transform':list(info['transform'])}]})
                annotations=list(p.annots() or []); widgets=list(p.widgets() or [])
                pages.append({'page':index,'rotation_degrees':p.rotation,'rect_points':list(p.rect),
                              'media_box_points':list(p.mediabox),'crop_box_points':list(p.cropbox),
                              'text_character_count':len(p.get_text()),'vector_path_count':len(p.get_drawings()),
                              'images':imgs,'annotation_count':len(annotations),'widget_count':len(widgets)})
            shared=[{'xref':int(x),'uses':u} for x,u in alluses.items() if len(u)>1]
            return {'type':'pdf','page_count':len(pages),'pages':pages,'shared_images':shared,
                    'notes':['Image resources can be repeated or clipped; xref 0 may be inline or unresolved. Drawing count is not logo count.',
                             'All coordinates use PyMuPDF page coordinates; visually inspect rendered pages.',
                             'Text counts are not OCR; no visual logo detection is performed.']}
    except InventoryError: raise
    except (RuntimeError,ValueError,OSError) as exc:
        raise InventoryError(f'Cannot inspect PDF: {exc}') from exc

def inputs_from(paths):
    result=[]
    for raw in paths:
        path=Path(raw).expanduser()
        if path.is_dir():
            result.extend(sorted(p for p in path.rglob('*') if p.is_file() and not p.is_symlink() and p.suffix.lower() in SUPPORTED))
        else:
            result.append(path)
    seen=set(); unique=[]
    for p in result:
        q=p.resolve()
        if q not in seen: unique.append(q);seen.add(q)
    return unique

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('paths',nargs='+',help='Images, .pptx, .pdf, or directories (recursive)')
    parser.add_argument('-o','--output',type=Path,help='Write a new JSON file; existing files are never overwritten (default stdout)')
    args=parser.parse_args(argv)
    files=inputs_from(args.paths)
    if not files:
        print('No supported files found.',file=sys.stderr);return 2
    records=[]; failures=0
    for path in files:
        try:
            if not path.is_file(): raise InventoryError('Input does not exist or is not a file.')
            suffix=path.suffix.lower()
            if suffix in IMAGE_EXTENSIONS: data={'type':'image',**picture_info(path)}
            elif suffix=='.pptx': data=inventory_pptx(path)
            elif suffix=='.pdf': data=inventory_pdf(path)
            else: raise InventoryError(f'Unsupported extension: {suffix}')
            incomplete=bool(data.get('incomplete'))
            if incomplete: failures+=1
            records.append({'path':str(path),'status':'partial' if incomplete else 'ok',**data})
        except (InventoryError,OSError,PermissionError) as exc:
            failures+=1;records.append({'path':str(path),'status':'error','error':str(exc)})
    report={'schema_version':1,'purpose':'resource_inventory_not_logo_detection','file_count':len(records),
            'failure_count':failures,'files':records}
    payload=json.dumps(report,ensure_ascii=False,indent=2)+'\n'
    try:
        if args.output:
            with args.output.open('x',encoding='utf-8') as f:f.write(payload)
        else:sys.stdout.write(payload)
    except OSError as exc:
        print(f'Cannot write output: {exc}',file=sys.stderr);return 2
    return 1 if failures else 0

if __name__=='__main__':
    raise SystemExit(main())

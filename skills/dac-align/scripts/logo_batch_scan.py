#!/usr/bin/env python3
"""Read-only resource inventory plus per-page candidate scans; results require review.

Input images, PDF, PPTX or directories are never modified. Requires the local
logo_inventory.py and logo_detect.py tools, Pillow, OpenCV, NumPy, Node+sharp;
PDF/PPT rendering also needs PyMuPDF, and PPT conversion needs LibreOffice and
LibreOffice (with an optional PPT skill wrapper). Detection is uncertain: skipped/failed pages and
all candidates remain pending, and absence of hits does not prove absence.
"""
from __future__ import annotations
import argparse, json, math, os, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
INVENTORY = HERE / 'logo_inventory.py'
DETECT = HERE / 'logo_detect.py'

def pages_arg(value):
    if not value or value.lower() == 'all': return None
    found = set()
    for part in value.split(','):
        try:
            a, sep, b = part.partition('-'); lo = int(a); hi = int(b) if sep else lo
        except ValueError: raise argparse.ArgumentTypeError('pages must be e.g. 1,3-5 or all')
        if lo < 1 or hi < lo or hi - lo > 9999: raise argparse.ArgumentTypeError('invalid page range')
        found.update(range(lo, hi + 1))
    return found

def run(cmd, timeout):
    # Node and LibreOffice can spawn descendants. Give each invocation a new
    # process group, and terminate the entire group on timeout (not just wrapper).
    child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=subprocess.DEVNULL, text=True,
                             start_new_session=(os.name == 'posix'))
    try:
        stdout, stderr = child.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == 'posix':
            try: os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError: pass
        else:
            child.kill()
        child.communicate()
        raise
    return subprocess.CompletedProcess(cmd, child.returncode, stdout, stderr)

RENDER_PAGE = r'''import fitz, math, sys
source, number, dpi, output = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
with fitz.open(source) as doc:
    page = doc[number-1]; r = page.rect
    pixels = math.ceil(r.width*dpi/72)*math.ceil(r.height*dpi/72)
    if not math.isfinite(r.width) or not math.isfinite(r.height) or pixels > 40000000:
        raise ValueError(f'page would exceed 40 million pixels: {pixels}')
    page.get_pixmap(matrix=fitz.Matrix(dpi/72,dpi/72),alpha=False).save(output)
'''

def ppt_to_pdf(source, temporary, timeout):
    wrapper = Path.home()/'.codex/skills/pptx/scripts/office/soffice.py'
    bundled = Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3'
    # Put a private copy in an isolated directory to avoid writing beside input.
    target = temporary/'source.pptx'; shutil.copyfile(source, target)
    if wrapper.is_file() and bundled.is_file():
        command = [str(bundled), str(wrapper), '--headless', '--convert-to', 'pdf', '--outdir', str(temporary), str(target)]
    else:
        # Portable fallback when the optional pptx skill is not installed. A
        # private LibreOffice profile avoids touching the user's live session.
        executable = shutil.which('soffice') or shutil.which('libreoffice')
        mac = Path('/Applications/LibreOffice.app/Contents/MacOS/soffice')
        if not executable and mac.is_file(): executable = str(mac)
        if not executable:
            raise ValueError('PPT rendering unavailable: install LibreOffice or the optional pptx skill wrapper')
        profile = (temporary/'lo-profile').resolve().as_uri()
        command = [executable, '-env:UserInstallation='+profile, '--headless', '--convert-to', 'pdf', '--outdir', str(temporary), str(target)]
    result = run(command, timeout)
    pdf = temporary/'source.pdf'
    if result.returncode != 0 or not pdf.is_file():
        raise ValueError('PPT to PDF rendering failed: '+(result.stderr or result.stdout)[-1200:])
    return pdf

def scan_file(record, out, svgs, args):
    source = Path(record['path']); item = {'source': str(source), 'type': record.get('type'), 'inventory_status': record.get('status'), 'pages': [], 'notes': [], 'coverage':'partial'}
    if record.get('status') == 'error':
        item['status']='inventory_error'; item['error']=record.get('error'); return item
    if record.get('status') == 'partial':
        item['notes'].append('Inventory incomplete; inspect inventory warnings. Visual detection remains incomplete.')
    itemdir=out/'sources'/f'{args.source_index:04d}'; itemdir.mkdir(parents=True)
    kind=record.get('type'); n=1 if kind == 'image' else record.get('page_count',0)
    if kind == 'image' and record.get('frames',1) > 1:
        # Pillow frame counts and cv2 decoding differ by format; do not silently
        # scan only the first frame and declare full coverage.
        item['status']='partial'
        item['notes'].append('Multi-frame raster is not scanned; split frames into separate images first.')
        item['pages']=[{'page':None,'frame':i,'status':'not_scanned','reason':'multi-frame raster unsupported','elapsed_seconds':0.0} for i in range(1,record['frames']+1)]
        return item
    if kind != 'image' and args.pages is not None:
        item['requested_out_of_range'] = sorted(p for p in args.pages if p > n)
        if item['requested_out_of_range']:
            item['notes'].append('Requested page numbers exceed document page count; these pages were not scanned.')
    if not n:
        item['status']='render_error'; item['error']='No pages reported by inventory'; return item
    tmp = tempfile.TemporaryDirectory(prefix='logo-scan-ppt-') if kind == 'pptx' else None
    doc = None
    try:
        if kind in ('pptx','pdf'):
            try: import fitz
            except ImportError as exc: raise ValueError('PDF/PPT rendering needs PyMuPDF (fitz)') from exc
            render_source = ppt_to_pdf(source, Path(tmp.name), args.timeout) if tmp else source
            doc = fitz.open(render_source)
            if doc.needs_pass: raise ValueError('PDF requires a password')
            if kind == 'pptx':
                item['notes'].append('PPT pages rendered using LibreOffice; fonts may be substituted or missing, so appearance and layout require checking in the intended PowerPoint environment.')
                if any(p.get('hidden') for p in record.get('pages',[])):
                    raise ValueError('Hidden PPT slides may be omitted or reordered during rendering; page mapping cannot be trusted')
            if len(doc) != n:
                raise ValueError(f'Rendered page count {len(doc)} differs from inventory count {n}; page mapping cannot be trusted')
        for page in range(1, n+1):
            start=time.monotonic()
            entry={'page': None if kind == 'image' else page, 'status':'pending', 'elapsed_seconds':None}
            item['pages'].append(entry)
            if kind != 'image' and args.pages is not None and page not in args.pages:
                entry.update(status='skipped', reason='not selected by --pages', elapsed_seconds=0.0); continue
            try:
                page_dir=itemdir/('image' if kind == 'image' else f'page-{page:04d}');page_dir.mkdir()
                if kind == 'image':
                    scan_image=source
                    coordinate_space='stored source image pixels (EXIF orientation must be 1)'
                else:
                    scan_image=page_dir/'page.png'
                    bounds=doc[page-1].rect
                    pixels=math.ceil(bounds.width*args.dpi/72)*math.ceil(bounds.height*args.dpi/72)
                    if pixels > 40000000: raise ValueError(f'Page rendering would exceed 40 million pixels ({pixels}); lower --dpi')
                    # Isolated process makes rendering subject to timeout and
                    # avoids taking down the inventory controller on failure.
                    try:
                        rr=run([sys.executable,'-c',RENDER_PAGE,str(render_source),str(page),str(args.dpi),str(scan_image)],args.timeout)
                        if rr.returncode or not scan_image.is_file(): raise ValueError('Page rendering failed: '+(rr.stderr or rr.stdout)[-1200:])
                    except (OSError, ValueError, subprocess.TimeoutExpired):
                        if scan_image.exists(): scan_image.unlink()
                        raise
                    coordinate_space=f'rendered page pixels, top-left origin, {args.dpi} DPI'
                resultfile=page_dir/'candidates.json'; preview=page_dir/'candidates.png'
                cmd=[sys.executable,str(DETECT),'--image',str(scan_image),'--output',str(resultfile),'--preview',str(preview),
                     '--min-width',str(args.min_width),'--max-width',str(args.max_width),'--scale-step',str(args.scale_step),
                     '--angles='+args.angles,'--min-score',str(args.min_score),'--max-dim',str(args.max_dim),'--top',str(args.top)]
                for svg in svgs: cmd += ['--svg',str(svg)]
                r=run(cmd,args.timeout)
                if r.returncode: raise ValueError('Candidate detection failed: '+(r.stderr or r.stdout)[-1200:])
                parsed=json.loads(resultfile.read_text(encoding='utf8'))
                if any(x.get('status') != 'needs_review' for x in parsed.get('regions',[])):
                    raise ValueError('Detector returned unexpected candidate status; review required')
                flag=parsed.get('candidate_limit_reached')
                if not isinstance(flag,bool): flag=None
                warning = ('Candidate limit reached; additional candidates were discarded. Consider increasing --top or adjusting the search; visual review remains required.' if flag is True else ('Detector did not report whether candidate results were truncated; completeness is unknown.' if flag is None else 'Candidate limit not reached; detection can still miss logos.'))
                entry.update(status='candidates_generated', candidate_count=len(parsed.get('regions',[])),
                    candidate_limit_reached=flag, candidate_limit_note=warning,
                    candidates=str(resultfile.relative_to(out)), preview=str(preview.relative_to(out)),
                    rendered_image=str(scan_image.relative_to(out)) if kind != 'image' else None,
                    coordinate_space=coordinate_space, visual_status='not_reviewed')
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
                entry.update(status='error', error=str(exc), visual_status='not_reviewed')
            entry['elapsed_seconds']=round(time.monotonic()-start,3)
        item['coverage']='full' if record.get('status')=='ok' and all(p['status']=='candidates_generated' for p in item['pages']) and not item.get('requested_out_of_range') else 'partial'
        item['status']='partial' if record.get('status')=='partial' or any(p['status']=='error' for p in item['pages']) or item.get('requested_out_of_range') else ('processed' if any(p['status']=='candidates_generated' for p in item['pages']) else 'not_scanned')
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        item['status']='render_error'; item['error']=str(exc)
        # Record every page instead of silently omitting unrendered pages.
        item['pages']=[{'page':p,'status':'not_scanned','reason':'source could not be reliably rendered','elapsed_seconds':0.0} for p in range(1,n+1)]
    finally:
        if doc: doc.close()
        if tmp: tmp.cleanup()
    return item

def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('paths',nargs='+',help='Images, PDF, PPTX or directories (recursive)')
    p.add_argument('--logo','--svg',dest='svg',type=Path,action='append',required=True,help='User-supplied transparent SVG/PNG; repeat for each source')
    p.add_argument('--out',type=Path,required=True,help='New output directory; must not exist')
    p.add_argument('--pages',type=pages_arg,default=None,help='PPT/PDF pages 1-based, e.g. 1,3-5; default all')
    p.add_argument('--dpi',type=int,default=110,help='Rendered PDF/PPT page DPI, default 110 (range 72–200)')
    p.add_argument('--timeout',type=int,default=120,help='Timeout per render or detection in seconds (range 5–600)')
    p.add_argument('--min-width',type=int,default=30);p.add_argument('--max-width',type=int,default=320)
    p.add_argument('--scale-step',type=float,default=1.13);p.add_argument('--angles',default='-8,0,8')
    p.add_argument('--min-score',type=float,default=.18);p.add_argument('--max-dim',type=int,default=1400);p.add_argument('--top',type=int,default=60)
    args=p.parse_args();out=args.out.expanduser().resolve()
    if out.exists():p.error('output directory already exists')
    if not out.parent.is_dir():p.error('output parent does not exist')
    if not (72 <= args.dpi <= 200 and 5 <= args.timeout <= 600):p.error('invalid dpi or timeout')
    svgs=[s.expanduser().resolve() for s in args.svg]
    if any(not s.is_file() or s.suffix.lower() not in ('.svg','.png') for s in svgs):p.error('every logo must exist and have .svg or .png suffix')
    if not INVENTORY.is_file() or not DETECT.is_file():p.error('inventory/detection helpers are missing')
    # Inventory before creating output directory, so output nested inside a
    # requested input directory cannot be accidentally included as input.
    try:
        inv=run([sys.executable,str(INVENTORY),*args.paths],args.timeout)
        if inv.returncode not in (0,1):raise ValueError((inv.stderr or inv.stdout)[-1200:])
        inventory=json.loads(inv.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        print(f'Inventory failed: {exc}',file=sys.stderr);return 2
    out.mkdir(exist_ok=False)
    (out/'inventory.json').write_text(json.dumps(inventory,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    begin=time.monotonic();entries=[]
    for index, record in enumerate(inventory['files'],1):
        args.source_index=index
        entries.append(scan_file(record,out,svgs,args))
    failures=sum(x['status']!='processed' for x in entries)
    coverage='full' if all(x.get('coverage')=='full' for x in entries) else 'partial'
    status='partial_with_errors' if failures else ('partial_selection_not_reviewed' if coverage=='partial' else 'candidate_scan_completed_not_reviewed')
    data={'schema_version':1,'status':status,'coverage':coverage,
          'limits':['All candidates require visual review. This is not proof of logo identity or complete coverage.',
                    'PPT previews use LibreOffice and may substitute fonts. Verify in intended PowerPoint.',
                    'Coordinate values refer to rendered page pixels, not PPT EMU or PDF object coordinates.',
                    'Files and pages excluded by --pages are not scanned.'],'logo_sources':[str(s) for s in svgs],
          'inventory':'inventory.json','elapsed_seconds':round(time.monotonic()-begin,3),'sources':entries}
    (out/'scan-index.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(f'Created {out}; {len(entries)} sources; {failures} with errors; coverage: {coverage}. All candidates need visual review.')
    return 1 if failures else 0

if __name__=='__main__':
    try:raise SystemExit(main())
    except (OSError, ValueError) as exc: print(f'Batch scan failed: {exc}',file=sys.stderr);raise SystemExit(2)

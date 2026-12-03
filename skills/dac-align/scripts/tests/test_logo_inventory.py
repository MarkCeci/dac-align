#!/usr/bin/env python3
"""Tests actual ordering, grouping, shared media, crop and non-destructive CLI."""
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from zipfile import ZipFile
from PIL import Image

SCRIPT=Path(__file__).resolve().parents[1]/'logo_inventory.py'
spec=importlib.util.spec_from_file_location('logo_inventory',SCRIPT)
inv=importlib.util.module_from_spec(spec);spec.loader.exec_module(inv)
P='http://schemas.openxmlformats.org/presentationml/2006/main'
A='http://schemas.openxmlformats.org/drawingml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PR='http://schemas.openxmlformats.org/package/2006/relationships'

def ppt_fixture(p):
    img=io.BytesIO();Image.new('RGB',(12,8),'purple').save(img,'PNG')
    ns=f'xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}" xmlns:asvg="http://schemas.microsoft.com/office/drawing/2016/SVG/main"'
    pres=f'<p:presentation {ns}><p:sldIdLst><p:sldId id="5" r:id="rId7"/><p:sldId id="6" r:id="rId3"/></p:sldIdLst><p:sldSz cx="10000" cy="7000"/></p:presentation>'
    rel=f'<Relationships xmlns="{PR}"><Relationship Id="rId7" Type="{R}/slide" Target="slides/slide7.xml"/><Relationship Id="rId3" Type="{R}/slide" Target="slides/slide3.xml"/></Relationships>'
    srel=f'<Relationships xmlns="{PR}"><Relationship Id="img" Type="{R}/image" Target="../media/image.png"/><Relationship Id="svg" Type="{R}/image" Target="../media/logo.svg"/><Relationship Id="layout" Type="{R}/slideLayout" Target="../slideLayouts/slideLayout1.xml"/></Relationships>'
    pic=f'<p:pic><p:nvPicPr><p:cNvPr id="10" name="logo pic"/></p:nvPicPr><p:blipFill><a:blip r:embed="img"><a:extLst><a:ext><asvg:svgBlip r:embed="svg"/></a:ext></a:extLst></a:blip><a:srcRect l="2500" t="1000"/></p:blipFill><p:spPr><a:xfrm rot="60000"><a:off x="4" y="5"/><a:ext cx="60" cy="30"/></a:xfrm></p:spPr></p:pic>'
    slide7=f'<p:sld {ns}><p:cSld><p:spTree><p:grpSp><p:nvGrpSpPr><p:cNvPr id="9" name="group"/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="100" y="200"/><a:ext cx="1000" cy="1000"/><a:chOff x="0" y="0"/><a:chExt cx="100" cy="100"/></a:xfrm></p:grpSpPr>{pic}</p:grpSp></p:spTree></p:cSld></p:sld>'
    slide3=f'<p:sld {ns} show="0"><p:cSld><p:spTree>{pic}</p:spTree></p:cSld></p:sld>'
    layout=f'<p:sldLayout {ns}><p:cSld><p:spTree/></p:cSld></p:sldLayout>'
    layoutrel=f'<Relationships xmlns="{PR}"><Relationship Id="master" Type="{R}/slideMaster" Target="../slideMasters/slideMaster1.xml"/></Relationships>'
    master=f'<p:sldMaster {ns}><p:cSld><p:spTree/></p:cSld></p:sldMaster>'
    with ZipFile(p,'w') as z:
        for name,data in {'ppt/presentation.xml':pres,'ppt/_rels/presentation.xml.rels':rel,
          'ppt/slides/slide7.xml':slide7,'ppt/slides/slide3.xml':slide3,
          'ppt/slides/_rels/slide7.xml.rels':srel,'ppt/slides/_rels/slide3.xml.rels':srel,
          'ppt/slideLayouts/slideLayout1.xml':layout,'ppt/slideLayouts/_rels/slideLayout1.xml.rels':layoutrel,
          'ppt/slideMasters/slideMaster1.xml':master}.items():z.writestr(name,data)
        z.writestr('ppt/media/image.png',img.getvalue())
        z.writestr('ppt/media/logo.svg','<svg xmlns="http://www.w3.org/2000/svg"/>')

class InventoryTests(unittest.TestCase):
    def test_images_and_cli_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); src=p/'source.png';out=p/'report.json';Image.new('RGBA',(21,17),'purple').save(src);before=src.read_bytes()
            proc=subprocess.run([sys.executable,str(SCRIPT),str(src),'-o',str(out)],capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            data=json.loads(out.read_text());self.assertEqual(data['files'][0]['width_px'],21);self.assertEqual(data['files'][0]['height_px'],17)
            old=out.read_bytes();proc=subprocess.run([sys.executable,str(SCRIPT),str(src),'-o',str(out)],capture_output=True,text=True)
            self.assertEqual(proc.returncode,2);self.assertEqual(old,out.read_bytes());self.assertEqual(before,src.read_bytes())
    def test_ppt_slide_order_shared_crop_and_group(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'fixture.pptx';ppt_fixture(p);before=p.read_bytes();data=inv.inventory_pptx(p)
            self.assertEqual(data['page_count'],2);self.assertEqual(data['pages'][0]['slide_part'],'ppt/slides/slide7.xml')
            self.assertEqual(data['pages'][1]['slide_part'],'ppt/slides/slide3.xml');self.assertTrue(data['pages'][1]['hidden'])
            pic=next(o for o in data['pages'][0]['slide_objects'] if o['kind']=='picture')
            self.assertEqual(pic['crop_1000th_percent']['l'],2500);self.assertEqual(pic['local_transform_emu']['off']['x'],4)
            self.assertEqual(pic['parent_groups'][0]['local_transform_emu']['off']['x'],100)
            self.assertEqual(pic['images'][0]['media']['width_px'],12)
            self.assertEqual(pic['images'][1]['role'],'svg_alternative');self.assertTrue(pic['images'][1]['target'].endswith('logo.svg'))
            shared=data['shared_media'];self.assertEqual(len(shared),2);self.assertTrue(all(x['pages']==[1,2] for x in shared));self.assertEqual(p.read_bytes(),before)
    def test_pdf_pages_shared_image_and_placements(self):
        try: import fitz
        except ImportError:self.skipTest('PyMuPDF unavailable')
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'test.pdf';buf=io.BytesIO();Image.new('RGB',(20,10),'red').save(buf,'PNG')
            doc=fitz.open();page=doc.new_page(width=250,height=200);xref=page.insert_image(fitz.Rect(10,10,110,60),stream=buf.getvalue());page.insert_image(fitz.Rect(120,10,220,60),xref=xref)
            page2=doc.new_page(width=250,height=200);page2.insert_image(fitz.Rect(10,10,110,60),xref=xref);doc.save(p);doc.close()
            data=inv.inventory_pdf(p);self.assertEqual(data['page_count'],2);self.assertEqual(len(data['pages'][0]['images']),1)
            self.assertEqual(len(data['pages'][0]['images'][0]['placements']),2);self.assertEqual(len(data['shared_images'][0]['uses']),3)
    def test_bad_missing_and_unknown_are_explicit(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'bad.pptx').write_bytes(b'not-a-zip')
            r=subprocess.run([sys.executable,str(SCRIPT),str(p/'bad.pptx'),str(p/'missing.pdf'),str(p/'unknown.x')],capture_output=True,text=True)
            self.assertEqual(r.returncode,1);report=json.loads(r.stdout);self.assertEqual(report['failure_count'],3)
            self.assertTrue(all(x['status']=='error' for x in report['files']))
    def test_ppt_missing_slide_layout_and_master_are_not_reported_complete(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);valid=p/'valid.pptx';ppt_fixture(valid)
            for removed,expected_status,needle in (
                ('ppt/slides/slide7.xml','error','missing slide part'),
                ('ppt/slideLayouts/slideLayout1.xml','partial','layout part is missing'),
                ('ppt/slideMasters/slideMaster1.xml','partial','master part is missing'),
                ('ppt/slideLayouts/_rels/slideLayout1.xml.rels','partial','no slideMaster relationship'),
                ('ppt/slides/_rels/slide7.xml.rels','partial','unresolved_relationship'),
            ):
                bad=p/(removed.split('/')[-1]+'.pptx')
                with ZipFile(valid) as zin,ZipFile(bad,'w') as zout:
                    for name in zin.namelist():
                        if name!=removed:zout.writestr(name,zin.read(name))
                run=subprocess.run([sys.executable,str(SCRIPT),str(bad)],capture_output=True,text=True)
                self.assertEqual(run.returncode,1,run.stderr);data=json.loads(run.stdout)
                self.assertEqual(data['failure_count'],1);record=data['files'][0];self.assertEqual(record['status'],expected_status)
                self.assertIn(needle,record.get('error','')+' '.join(record.get('warnings',[])))
    def test_pdf_inline_image_inventoried_with_placement(self):
        try: import fitz
        except ImportError:self.skipTest('PyMuPDF unavailable')
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'inline.pdf'; doc=fitz.open();page=doc.new_page(width=100,height=100)
            xref=doc.get_new_xref();doc.update_object(xref,'<< >>')
            doc.update_stream(xref,b'q 20 0 0 20 10 10 cm BI /W 1 /H 1 /CS /RGB /BPC 8 ID \xff\x00\x00 EI Q')
            page.set_contents(xref);doc.save(path);doc.close()
            data=inv.inventory_pdf(path);image=data['pages'][0]['images'][0]
            self.assertEqual(image['kind'],'inline_or_unresolved_xref');self.assertEqual(image['xref'],0)
            self.assertEqual((image['width_px'],image['height_px']),(1,1))
            self.assertEqual(image['placements'][0]['rect'],[10.0,70.0,30.0,90.0])
    def test_decompression_bomb_reports_error_and_continues(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);valid=p/'valid.png';bomb=p/'large.png';Image.new('RGB',(1,1),'red').save(valid)
            data=bytearray(valid.read_bytes());data[16:20]=(100000).to_bytes(4,'big');data[20:24]=(100000).to_bytes(4,'big')
            data[29:33]=(zlib.crc32(data[12:29])&0xffffffff).to_bytes(4,'big');bomb.write_bytes(data)
            run=subprocess.run([sys.executable,str(SCRIPT),str(bomb),str(valid)],capture_output=True,text=True)
            self.assertEqual(run.returncode,1,run.stderr);report=json.loads(run.stdout)
            self.assertEqual(report['failure_count'],1);self.assertEqual(report['files'][0]['status'],'error')
            self.assertIn('decompression bomb',report['files'][0]['error'].lower());self.assertEqual(report['files'][1]['status'],'ok')
    def test_missing_optional_dependencies_are_explicit(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);image=p/'valid.png';pdf=p/'input.pdf';Image.new('RGB',(2,2),'red').save(image);pdf.write_bytes(b'%PDF-1.4')
            run=subprocess.run([sys.executable,'-S',str(SCRIPT),str(image),str(pdf)],capture_output=True,text=True)
            self.assertEqual(run.returncode,1,run.stderr);report=json.loads(run.stdout)
            self.assertEqual(report['failure_count'],2)
            self.assertIn('Pillow',report['files'][0]['error']);self.assertIn('PyMuPDF',report['files'][1]['error'])

if __name__=='__main__':unittest.main()

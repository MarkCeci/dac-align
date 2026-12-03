"""Behavior checks for read-only batch scanning and truthful page statuses."""
import hashlib, importlib.util, json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from PIL import Image,ImageDraw

HERE=Path(__file__).resolve().parents[1]; TOOL=HERE/'logo_batch_scan.py'
SVG='<svg xmlns="http://www.w3.org/2000/svg" width="120" height="40"><path fill="white" d="M0 5H15V35H0Z M28 5H43V35H28Z M56 5H71V35H56Z M84 5H99V35H84Z M108 5H120V35H108Z"/></svg>'

class BatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.p=Path(self.tmp.name);self.svg=self.p/'white.svg';self.svg.write_text(SVG)
        self.image=self.p/'image.png'; im=Image.new('RGB',(480,240),(41,21,61)); d=ImageDraw.Draw(im)
        for x,w in [(0,15),(28,15),(56,15),(84,15),(108,12)]:d.rectangle((150+x,105,150+x+w-1,134),fill='white')
        im.save(self.image)
    def tearDown(self):self.tmp.cleanup()
    def call(self, inputfile, out, *extra):
        return subprocess.run([sys.executable,str(TOOL),str(inputfile),'--svg',str(self.svg),'--out',str(out),'--min-width','120','--max-width','120','--angles=0','--min-score','.1','--top','15','--max-dim','600',*extra],capture_output=True,text=True,timeout=30)
    def test_image_positive_and_no_write_to_source(self):
        before=self.image.read_bytes(); out=self.p/'result';result=self.call(self.image,out)
        self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(self.image.read_bytes(),before)
        index=json.loads((out/'scan-index.json').read_text());page=index['sources'][0]['pages'][0]; self.assertEqual(page['visual_status'],'not_reviewed')
        data=json.loads((out/page['candidates']).read_text());self.assertTrue(all(x['status']=='needs_review' for x in data['regions']))
        self.assertTrue(any(abs(x['box'][0]-150)<=3 and abs(x['box'][1]-105)<=3 for x in data['regions']))
        self.assertTrue((out/page['preview']).exists())
    def test_candidate_truncation_is_exposed_in_page_index(self):
        out=self.p/'limited';result=self.call(self.image,out,'--top','1')
        self.assertEqual(result.returncode,0,result.stderr)
        index=json.loads((out/'scan-index.json').read_text());page=index['sources'][0]['pages'][0]
        candidates=json.loads((out/page['candidates']).read_text())
        self.assertEqual(page['candidate_limit_reached'],candidates['candidate_limit_reached'])
        self.assertIs(page['candidate_limit_reached'],True)
        self.assertIn('discarded',page['candidate_limit_note'])
        self.assertEqual(page['visual_status'],'not_reviewed')
    def test_no_truncation_does_not_claim_complete_detection(self):
        Image.new('RGB',(480,240),(0,0,0)).save(self.image)
        out=self.p/'blank';result=self.call(self.image,out,'--top','1')
        self.assertEqual(result.returncode,0,result.stderr)
        index=json.loads((out/'scan-index.json').read_text());page=index['sources'][0]['pages'][0]
        self.assertIs(page['candidate_limit_reached'],False)
        self.assertIn('still miss logos',page['candidate_limit_note'])
        self.assertEqual(page['visual_status'],'not_reviewed')
    def test_pdf_page_selection_and_skipped(self):
        try: import fitz
        except ImportError:self.skipTest('PyMuPDF unavailable')
        doc=fitz.open();doc.new_page(width=480,height=240).insert_image(fitz.Rect(0,0,480,240),filename=str(self.image));doc.new_page(width=480,height=240)
        source=self.p/'test.pdf';doc.save(source);doc.close(); raw=source.read_bytes();out=self.p/'pdf-out'
        result=self.call(source,out,'--pages','1','--dpi','72');self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(source.read_bytes(),raw); index=json.loads((out/'scan-index.json').read_text()); pages=index['sources'][0]['pages'];self.assertEqual(len(pages),2)
        self.assertEqual(pages[0]['status'],'candidates_generated');self.assertEqual(pages[1]['status'],'skipped')
        self.assertEqual(index['coverage'],'partial');self.assertEqual(index['status'],'partial_selection_not_reviewed');self.assertEqual(index['sources'][0]['coverage'],'partial')
        self.assertIn('rendered page pixels',pages[0]['coordinate_space']);self.assertTrue((out/pages[0]['rendered_image']).exists())
    def test_existing_output_and_bad_svg_do_not_overwrite(self):
        out=self.p/'exists';out.mkdir();(out/'keep').write_text('unchanged');result=self.call(self.image,out)
        self.assertNotEqual(result.returncode,0);self.assertEqual((out/'keep').read_text(),'unchanged')
        self.svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"><rect width="40" height="40" fill="black"/></svg>')
        result=self.call(self.image,self.p/'bad');self.assertEqual(result.returncode,1)
        index=json.loads((self.p/'bad'/'scan-index.json').read_text());self.assertEqual(index['sources'][0]['pages'][0]['status'],'error')
    def test_unselected_document_is_not_claimed_scanned(self):
        try: import fitz
        except ImportError:self.skipTest('PyMuPDF unavailable')
        doc=fitz.open();doc.new_page();source=self.p/'one.pdf';doc.save(source);doc.close();out=self.p/'skip'
        result=self.call(source,out,'--pages','3');self.assertEqual(result.returncode,1,result.stderr)
        index=json.loads((out/'scan-index.json').read_text());self.assertEqual(index['sources'][0]['status'],'partial');self.assertEqual(index['sources'][0]['pages'][0]['status'],'skipped');self.assertEqual(index['sources'][0]['requested_out_of_range'],[3])
    def test_partial_valid_and_out_of_range_pages_are_explicit(self):
        try: import fitz
        except ImportError:self.skipTest('PyMuPDF unavailable')
        doc=fitz.open();doc.new_page();doc.new_page();source=self.p/'two.pdf';doc.save(source);doc.close();out=self.p/'partial'
        result=self.call(source,out,'--pages','1,3');self.assertEqual(result.returncode,1,result.stderr)
        index=json.loads((out/'scan-index.json').read_text());self.assertEqual(index['status'],'partial_with_errors');self.assertEqual(index['coverage'],'partial')
        entry=index['sources'][0];self.assertEqual(entry['requested_out_of_range'],[3]);self.assertEqual(entry['pages'][1]['status'],'skipped')
    def test_multiframe_tiff_is_not_silently_first_frame_only(self):
        source=self.p/'two.tif';Image.new('RGB',(30,30),'red').save(source,save_all=True,append_images=[Image.new('RGB',(30,30),'blue')]);out=self.p/'frames'
        result=self.call(source,out);self.assertEqual(result.returncode,1,result.stderr)
        index=json.loads((out/'scan-index.json').read_text());entry=index['sources'][0];self.assertEqual(index['coverage'],'partial');self.assertEqual(entry['status'],'partial');self.assertEqual([p['frame'] for p in entry['pages']],[1,2]);self.assertTrue(all(p['status']=='not_scanned' for p in entry['pages']))
    def test_large_pdf_page_is_rejected_without_rendering(self):
        try: import fitz
        except ImportError:self.skipTest('PyMuPDF unavailable')
        doc=fitz.open();doc.new_page(width=10000,height=10000);source=self.p/'large.pdf';doc.save(source);doc.close();out=self.p/'largeout'
        result=self.call(source,out,'--dpi','200');self.assertEqual(result.returncode,1,result.stderr)
        page=json.loads((out/'scan-index.json').read_text())['sources'][0]['pages'][0];self.assertEqual(page['status'],'error');self.assertIn('40 million pixels',page['error'])
        self.assertFalse((out/'sources'/'0001'/'page-0001'/'page.png').exists())
    @unittest.skipUnless(os.name=='posix','process group check requires POSIX')
    def test_timeout_terminates_spawned_process_group(self):
        spec=importlib.util.spec_from_file_location('batch',TOOL);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        marker=self.p/'grandchild-survived'; grandchild='import pathlib,sys,time;time.sleep(3);pathlib.Path(sys.argv[1]).write_text("survived")'
        code='import subprocess,sys,time;subprocess.Popen([sys.executable,"-c",sys.argv[2],sys.argv[1]]);time.sleep(60)'
        with self.assertRaises(subprocess.TimeoutExpired):module.run([sys.executable,'-c',code,str(marker),grandchild],1)
        time.sleep(3);self.assertFalse(marker.exists(),'grandchild survived timeout and wrote marker')
if __name__=='__main__':unittest.main()

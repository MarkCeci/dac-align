"""Behavior tests for read-only edge matching with user-supplied masters."""
import json, subprocess, tempfile, unittest
from pathlib import Path
import cv2
import numpy as np
from PIL import Image

SCRIPT = Path(__file__).resolve().parents[1] / 'logo_detect.py'
SVG = '''<svg xmlns="http://www.w3.org/2000/svg" width="120" height="55" viewBox="0 0 120 55"><rect x="4" y="4" width="30" height="44" fill="white"/><circle cx="63" cy="26" r="20" fill="white"/><path d="M90 26 L103 4 L116 26 L103 48 Z" fill="white"/></svg>'''

class DetectTest(unittest.TestCase):
    def setUp(self):
        self.work=tempfile.TemporaryDirectory(); self.p=Path(self.work.name)
        self.svg=self.p/'approved-white.svg'; self.svg.write_text(SVG,encoding='utf8')
        self.target=self.p/'target.png'
        self.json=self.p/'candidates.json'; self.preview=self.p/'preview.png'
    def tearDown(self): self.work.cleanup()
    def create(self, light_logo):
        # Fixed geometry with contrasting color; true location is (140,100),
        # which exercises the CLI rather than matching its own internal edge map.
        bg=35 if light_logo else 240; fill=240 if light_logo else 35
        image=np.full((300,420,3),bg,np.uint8)
        cv2.rectangle(image,(144,104),(173,147),(fill,)*3,-1)
        cv2.circle(image,(203,126),20,(fill,)*3,-1)
        cv2.fillPoly(image,[np.array([[230,126],[243,104],[256,126],[243,148]])],(fill,)*3)
        cv2.imwrite(str(self.target),image)
    def run_tool(self,*extra):
        command=['python3',str(SCRIPT),'--image',str(self.target),'--svg',str(self.svg),'--min-width','110','--max-width','110','--angles=0','--min-score=.12','--top','10','--output',str(self.json),'--preview',str(self.preview)]
        return subprocess.run(command+list(extra),capture_output=True,text=True)
    def test_contrasting_foreground_both_polarities(self):
        for light in (True,False):
            self.create(light); self.json.unlink(missing_ok=True);self.preview.unlink(missing_ok=True)
            before=self.target.read_bytes(); result=self.run_tool()
            self.assertEqual(result.returncode,0,result.stderr)
            data=json.loads(self.json.read_text()); self.assertEqual(data['status'],'candidates_only')
            self.assertTrue(all(r['status']=='needs_review' for r in data['regions']))
            self.assertTrue(any(abs(r['box'][0]-144)<10 and abs(r['box'][1]-104)<10 for r in data['regions']),data['regions'])
            self.assertEqual(before,self.target.read_bytes())
    def test_rotated_target_with_original_coordinate_roi(self):
        self.create(True)
        image=cv2.imread(str(self.target)); crop=image[90:165,130:270].copy()
        # Rotate the isolated high-contrast mark without touching the source SVG.
        image[:]=35
        rotation=cv2.getRotationMatrix2D((70,37.5),-8,1)
        crop=cv2.warpAffine(crop,rotation,(140,75),borderValue=(35,35,35))
        image[90:165,130:270]=crop;cv2.imwrite(str(self.target),image)
        result=self.run_tool('--angles=8','--roi=120,80,160,100')
        self.assertEqual(result.returncode,0,result.stderr)
        data=json.loads(self.json.read_text());self.assertEqual(data['search_roi'],[120,80,160,100])
        self.assertTrue(any(125<=r['box'][0]<=155 and 90<=r['box'][1]<=120 for r in data['regions']),data['regions'])
        self.assertEqual((data['image_width'],data['image_height']),(420,300))
    def test_multiscale_search(self):
        self.create(True)
        image=cv2.imread(str(self.target)); mark=image[100:155,140:260].copy()
        image[:]=35
        # The second test size differs materially from the SVG and first case.
        scaled=cv2.resize(mark,(168,77),interpolation=cv2.INTER_LINEAR)
        image[120:197,100:268]=scaled;cv2.imwrite(str(self.target),image)
        command=['python3',str(SCRIPT),'--image',str(self.target),'--svg',str(self.svg),'--min-width','100','--max-width','190','--scale-step','1.10','--angles=0','--min-score=.12','--top','10','--output',str(self.json)]
        result=subprocess.run(command,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        regions=json.loads(self.json.read_text())['regions']
        self.assertTrue(any(90<=r['box'][0]<=120 and 115<=r['box'][1]<=135 and 140<=r['box'][2]<=190 for r in regions),regions)
    def test_transparent_white_mark_is_not_lost_on_white_matte(self):
        self.create(True)
        original=cv2.imread(str(self.target)); mask=(original[:,:,0]>200)
        rgba=np.zeros((original.shape[0],original.shape[1],4),np.uint8)
        rgba[mask,:3]=255;rgba[mask,3]=255
        cv2.imwrite(str(self.target),rgba)
        source=self.target.read_bytes();result=self.run_tool()
        self.assertEqual(result.returncode,0,result.stderr)
        regions=json.loads(self.json.read_text())['regions']
        self.assertTrue(any(abs(r['box'][0]-144)<10 and abs(r['box'][1]-104)<10 for r in regions),regions)
        self.assertEqual(source,self.target.read_bytes())
    def test_16_bit_png_uses_matching_8_bit_preview(self):
        self.create(True)
        source=cv2.imread(str(self.target)).astype(np.uint16) * 257
        self.assertTrue(cv2.imwrite(str(self.target),source))
        original=self.target.read_bytes(); result=self.run_tool()
        self.assertEqual(result.returncode,0,result.stderr)
        regions=json.loads(self.json.read_text())['regions']
        self.assertTrue(any(abs(r['box'][0]-144)<10 and abs(r['box'][1]-104)<10 for r in regions),regions)
        self.assertEqual(original,self.target.read_bytes())
    def test_rejects_non_normal_exif_orientation_before_writing(self):
        self.create(True)
        jpg=self.p/'oriented.jpg'; exif=Image.Exif(); exif[274]=6
        Image.fromarray(cv2.cvtColor(cv2.imread(str(self.target)),cv2.COLOR_BGR2RGB)).save(jpg,exif=exif)
        original=jpg.read_bytes()
        result=subprocess.run(['python3',str(SCRIPT),'--image',str(jpg),'--svg',str(self.svg),'--output',str(self.json),'--preview',str(self.preview)],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('EXIF orientation 6',result.stderr)
        self.assertFalse(self.json.exists());self.assertFalse(self.preview.exists())
        self.assertEqual(original,jpg.read_bytes())

    def test_accepts_multicolour_svg_for_silhouette_only(self):
        self.create(True)
        self.svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="120" height="55"><rect x="0" y="0" width="40" height="40" fill="white"/><rect x="80" y="5" width="20" height="20" fill="black" opacity="0.5"/></svg>')
        result=self.run_tool()
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(self.json.exists());self.assertTrue(self.preview.exists())

    def test_missing_output_parent_leaves_no_preview(self):
        self.create(True)
        impossible=self.p/'missing'/'candidates.json'
        result=subprocess.run(['python3',str(SCRIPT),'--image',str(self.target),'--svg',str(self.svg),'--output',str(impossible),'--preview',str(self.preview)],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0);self.assertFalse(self.preview.exists());self.assertFalse(impossible.exists())

    def test_reports_nonoverlap_candidates_truncated_by_top(self):
        self.create(True)
        image=cv2.imread(str(self.target)); original=image[90:160,135:260].copy()
        image[180:250,275:400]=original
        self.assertTrue(cv2.imwrite(str(self.target),image))
        result=self.run_tool('--top','1')
        self.assertEqual(result.returncode,0,result.stderr)
        data=json.loads(self.json.read_text())
        self.assertEqual(len(data['regions']),1)
        self.assertIs(data['candidate_limit_reached'],True)
        self.assertIn('未输出',data['truncation_notice'])
        self.assertIn('候选已截断',result.stderr)
        self.json.unlink();self.preview.unlink()
        result=self.run_tool('--top','10')
        self.assertEqual(result.returncode,0,result.stderr)
        data=json.loads(self.json.read_text())
        self.assertGreaterEqual(len(data['regions']),2)
        self.assertIs(data['candidate_limit_reached'],False)
        self.assertIn('不保证',data['truncation_notice'])
    def test_indexed_transparent_png_supported(self):
        self.create(True)
        from PIL import Image,ImageDraw
        logo=self.p/'indexed.png';im=Image.new('P',(120,55),0);im.putpalette([0,0,0,180,40,200]+[0]*762);ImageDraw.Draw(im).rectangle((4,4,100,48),fill=1);im.save(logo,transparency=0)
        command=['python3',str(SCRIPT),'--image',str(self.target),'--logo',str(logo),'--min-width','110','--max-width','110','--angles=0','--min-score=.12','--top','10','--output',str(self.json)]
        r=subprocess.run(command,capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stderr)
    def test_transparent_png_master_accepted_opaque_png_rejected(self):
        self.create(True)
        logo=self.p/'color.png';im=np.zeros((55,120,4),dtype=np.uint8);im[4:48,4:20]=[120,20,240,255];im[6:48,43:56]=[40,160,220,255];cv2.imwrite(str(logo),im)
        command=['python3',str(SCRIPT),'--image',str(self.target),'--logo',str(logo),'--min-width','110','--max-width','110','--angles=0','--min-score=.12','--top','10','--output',str(self.json)]
        r=subprocess.run(command,capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stderr)
        self.json.unlink();cv2.imwrite(str(logo),np.ones((55,120,3),dtype=np.uint8)*255);r=subprocess.run(command,capture_output=True,text=True);self.assertNotEqual(r.returncode,0);self.assertFalse(self.json.exists())
    def test_blank_has_no_candidates(self):
        cv2.imwrite(str(self.target),np.full((200,260,3),160,np.uint8))
        result=self.run_tool();self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(self.json.read_text())['regions'],[])
    def test_accepts_coloured_svg_and_refuses_existing_output(self):
        self.create(True); original=self.target.read_bytes();self.json.write_text('protect')
        result=self.run_tool();self.assertNotEqual(result.returncode,0);self.assertEqual(self.json.read_text(),'protect');self.assertEqual(original,self.target.read_bytes())
        self.json.unlink();self.svg.write_text(SVG.replace('fill="white"','fill="purple"'))
        result=self.run_tool();self.assertEqual(result.returncode,0,result.stderr);self.assertTrue(self.json.exists())

if __name__=='__main__': unittest.main()

"""End-to-end safety and behavior tests for planar two-stage repair."""
import json
import subprocess
import sys
import tempfile
import struct
import unittest
from pathlib import Path
from PIL import Image, ImageDraw, ImageCms, PngImagePlugin
import numpy as np

SCRIPT=Path(__file__).resolve().parents[1]/'planar_logo_repair.py'


class PlanarTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.p=Path(self.tmp.name)
        self.svg=self.p/'user-original.svg';self.svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="240"><rect x="20" y="15" width="900" height="160" fill="#7040ac"/></svg>')
        self.region='[110,70,400,150]';self.quad='[[120,94],[380,94],[380,128],[120,128]]'
        image=Image.new('RGB',(500,220),(48,19,69));draw=ImageDraw.Draw(image)
        for x in range(128,370,24):draw.rectangle((x,99,x+9,119),fill=(235,230,236))
        self.img=self.p/'input.png'; image.save(self.img)
    def tearDown(self):self.tmp.cleanup()
    def run_tool(self,*args):return subprocess.run([sys.executable,str(SCRIPT),*map(str,args)],capture_output=True,text=True)
    def mask(self):
        out=self.p/'mask';r=self.run_tool('mask','--image',self.img,'--region',self.region,'--out',out,'--color','EBE6EC','--tolerance','20','--expand','3');self.assertEqual(r.returncode,0,r.stderr);return out
    def clean(self, mask):
        out=self.p/'clean';r=self.run_tool('clean','--image',self.img,'--mask',mask,'--region',self.region,'--out',out,'--mask-reviewed','--flat-scene');self.assertEqual(r.returncode,0,r.stderr);return out
    def test_complete_flow_and_no_changes_outside_region(self):
        original_bytes=self.img.read_bytes(); mask=self.mask();self.assertEqual(json.loads((mask/'mask-info.json').read_text())['status'],'needs_review')
        clean=self.clean(mask/'candidate-mask.png');self.assertEqual(json.loads((clean/'prepare.json').read_text())['status'],'needs_clean_visual_review')
        out=self.p/'result';r=self.run_tool('compose','--prepared',clean,'--logo',self.svg,'--quad',self.quad,'--color','EBE6EC','--out',out,'--clean-reviewed','--geometry-reviewed','--monochrome-reviewed')
        self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads((out/'result.json').read_text())['status'],'needs_final_visual_review')
        self.assertEqual(self.img.read_bytes(),original_bytes)
        with Image.open(self.img) as a,Image.open(out/'result.png') as b:
            a=np.asarray(a.convert('RGBA'));b=np.asarray(b.convert('RGBA'));self.assertEqual(a.shape,b.shape)
        changed=np.any(a!=b,axis=2);allowed=np.zeros(changed.shape,bool);allowed[70:150,110:400]=True
        self.assertTrue(changed.any());self.assertFalse((changed & ~allowed).any())
        self.assertTrue((out/'final-review.png').is_file())
    def test_png_master_and_translucent_multicolour_are_safe(self):
        mask=self.mask();clean=self.clean(mask/'candidate-mask.png')
        png=self.p/'master.png';master=Image.new('RGBA',(1000,240),(0,0,0,0));ImageDraw.Draw(master).rectangle((20,15,920,175),fill=(100,40,170,255));master.save(png)
        out=self.p/'png-result';args=['compose','--prepared',clean,'--logo',png,'--quad',self.quad,'--color','EBE6EC','--out',out,'--clean-reviewed','--geometry-reviewed','--monochrome-reviewed'];r=self.run_tool(*args);self.assertEqual(r.returncode,0,r.stderr)
        master.putpixel((50,50),(220,60,40,120));master.save(png);out2=self.p/'coloured-result';args[args.index(out)]=out2;r=self.run_tool(*args);self.assertNotEqual(r.returncode,0);self.assertIn('多色',r.stderr);self.assertFalse(out2.exists())
        args[args.index(out2)]=self.p/'unchecked';args.remove('--monochrome-reviewed');r=self.run_tool(*args);self.assertNotEqual(r.returncode,0);self.assertIn('单色',r.stderr)
    def test_indexed_transparent_png_supported(self):
        mask=self.mask();clean=self.clean(mask/'candidate-mask.png');png=self.p/'indexed.png'
        im=Image.new('P',(1000,240),0);palette=[0,0,0,100,40,170]+[0]*762;im.putpalette(palette);ImageDraw.Draw(im).rectangle((20,15,920,175),fill=1);im.info['transparency']=0;im.save(png,transparency=0)
        out=self.p/'indexed-result';r=self.run_tool('compose','--prepared',clean,'--logo',png,'--quad',self.quad,'--color','EBE6EC','--out',out,'--clean-reviewed','--geometry-reviewed','--monochrome-reviewed');self.assertEqual(r.returncode,0,r.stderr)
    def test_opaque_png_master_is_rejected(self):
        mask=self.mask();clean=self.clean(mask/'candidate-mask.png');png=self.p/'opaque.png';Image.new('RGB',(1000,240),(100,40,170)).save(png)
        out=self.p/'opaque-result';r=self.run_tool('compose','--prepared',clean,'--logo',png,'--quad',self.quad,'--color','EBE6EC','--out',out,'--clean-reviewed','--geometry-reviewed','--monochrome-reviewed');self.assertNotEqual(r.returncode,0);self.assertFalse(out.exists())
    def test_flags_are_mandatory(self):
        mask=self.mask();out=self.p/'clean';r=self.run_tool('clean','--image',self.img,'--mask',mask/'candidate-mask.png','--region',self.region,'--out',out);self.assertNotEqual(r.returncode,0);self.assertFalse(out.exists())
        clean=self.clean(mask/'candidate-mask.png');out=self.p/'compose';r=self.run_tool('compose','--prepared',clean,'--logo',self.svg,'--quad',self.quad,'--color','FFFFFF','--out',out);self.assertNotEqual(r.returncode,0);self.assertFalse(out.exists())
    def test_reject_invalid_svg_and_modified_intermediate(self):
        mask=self.mask();clean=self.clean(mask/'candidate-mask.png');fake=self.p/'invalid.svg';fake.write_text('<svg/>');out=self.p/'compose'
        r=self.run_tool('compose','--prepared',clean,'--svg',fake,'--quad',self.quad,'--color','FFFFFF','--out',out,'--clean-reviewed','--geometry-reviewed','--monochrome-reviewed');self.assertNotEqual(r.returncode,0);self.assertFalse(out.exists())
        (clean/'clean.png').write_bytes(b'tampered');r=self.run_tool('compose','--prepared',clean,'--logo',self.svg,'--quad',self.quad,'--color','FFFFFF','--out',out,'--clean-reviewed','--geometry-reviewed','--monochrome-reviewed');self.assertNotEqual(r.returncode,0);self.assertIn('已变化',r.stderr)
    def test_reject_complex_or_outside_mask_and_never_overwrite(self):
        mask=self.mask();out=self.p/'mask';before=(out/'candidate-mask.png').read_bytes();r=self.run_tool('mask','--image',self.img,'--region',self.region,'--out',out,'--color','EBE6EC');self.assertNotEqual(r.returncode,0);self.assertEqual(before,(out/'candidate-mask.png').read_bytes())
        im=Image.open(mask/'candidate-mask.png');im.putpixel((1,1),255);im.save(self.p/'bad.png');r=self.run_tool('clean','--image',self.img,'--mask',self.p/'bad.png','--region',self.region,'--out',self.p/'bad','--mask-reviewed','--flat-scene');self.assertNotEqual(r.returncode,0);self.assertFalse((self.p/'bad').exists())
        rng=np.random.default_rng(42); noise=rng.integers(0,256,(220,500,3),dtype='uint8');Image.fromarray(noise).save(self.p/'noisy.png')
        r=self.run_tool('clean','--image',self.p/'noisy.png','--mask',mask/'candidate-mask.png','--region',self.region,'--out',self.p/'noisy','--mask-reviewed','--flat-scene');self.assertNotEqual(r.returncode,0);self.assertIn('背景复杂度',r.stderr)
    def test_reject_bad_quad_and_low_resolution(self):
        mask=self.mask();clean=self.clean(mask/'candidate-mask.png');out=self.p/'bad-quad';r=self.run_tool('compose','--prepared',clean,'--logo',self.svg,'--quad','[[120,90],[122,90],[122,92],[120,92]]','--color','FFFFFF','--out',out,'--clean-reviewed','--geometry-reviewed','--monochrome-reviewed');self.assertNotEqual(r.returncode,0);self.assertFalse(out.exists())
        r=self.run_tool('mask','--image',self.img,'--region','[0,0,3,3]','--out',self.p/'tiny','--color','FFFFFF');self.assertNotEqual(r.returncode,0)
    def test_sampled_color_must_come_from_a_valid_original_pixel(self):
        out=self.p/'sample-mask';r=self.run_tool('mask','--image',self.img,'--region',self.region,'--out',out,'--color-sample','[130,105]','--tolerance','20','--expand','3');self.assertEqual(r.returncode,0,r.stderr)
        meta=json.loads((out/'mask-info.json').read_text());self.assertEqual(meta['color_rgb'],[235,230,236]);self.assertEqual(meta['color_selection']['points'],[[130,105]])
        clean=self.clean(out/'candidate-mask.png');result=self.p/'sample-result';r=self.run_tool('compose','--prepared',clean,'--logo',self.svg,'--quad',self.quad,'--color-sample','[130,105]','--out',result,'--clean-reviewed','--geometry-reviewed','--monochrome-reviewed');self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads((result/'result.json').read_text())['color_rgb'],[235,230,236])
        r=self.run_tool('mask','--image',self.img,'--region',self.region,'--out',self.p/'bad-sample','--color-sample','[10,10]');self.assertNotEqual(r.returncode,0)
    def test_reject_exif_orientation_before_using_pixel_coordinates(self):
        exif=Image.Exif();exif[274]=6
        p=self.p/'rotated.jpg'
        with Image.open(self.img) as im: im.save(p,exif=exif)
        r=self.run_tool('mask','--image',p,'--region',self.region,'--out',self.p/'orientation-out','--color','EBE6EC')
        self.assertNotEqual(r.returncode,0);self.assertIn('EXIF 方向',r.stderr);self.assertFalse((self.p/'orientation-out').exists())
    def test_preserve_rgb_icc_in_clean_result_and_visual_evidence(self):
        p3=Path('/System/Library/ColorSync/Profiles/Display P3.icc')
        icc=p3.read_bytes() if p3.exists() else ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
        p=self.p/'tagged.png'
        with Image.open(self.img) as im:im.save(p,icc_profile=icc)
        self.img=p
        m=self.mask()
        with Image.open(m/'mask-review.png') as im:self.assertEqual(im.info.get('icc_profile'),icc)
        clean=self.clean(m/'candidate-mask.png')
        for name in ('original.png','clean.png','clean-review.png'):
            with Image.open(clean/name) as im:self.assertEqual(im.info.get('icc_profile'),icc,name)
        out=self.p/'icc-result';r=self.run_tool('compose','--prepared',clean,'--logo',self.svg,'--quad',self.quad,'--color','EBE6EC','--out',out,'--clean-reviewed','--geometry-reviewed','--monochrome-reviewed');self.assertEqual(r.returncode,0,r.stderr)
        for name in ('result.png','final-review.png'):
            with Image.open(out/name) as im:self.assertEqual(im.info.get('icc_profile'),icc,name)
    def test_reject_transparent_mask_instead_of_ignoring_alpha(self):
        mask=Image.new('RGBA',(500,220),(255,255,255,0));ImageDraw.Draw(mask).rectangle((130,100,170,120),fill=(255,255,255,255));p=self.p/'alpha-mask.png';mask.save(p)
        out=self.p/'alpha-clean';r=self.run_tool('clean','--image',self.img,'--mask',p,'--region',self.region,'--out',out,'--mask-reviewed','--flat-scene')
        self.assertNotEqual(r.returncode,0);self.assertIn('透明/半透明',r.stderr);self.assertFalse(out.exists())
    def test_reject_unsupported_colour_metadata_and_mode(self):
        info=PngImagePlugin.PngInfo();info.add(b'gAMA',struct.pack('!I',45455));p=self.p/'gamma.png'
        with Image.open(self.img) as im:im.save(p,pnginfo=info)
        r=self.run_tool('mask','--image',p,'--region',self.region,'--out',self.p/'gamma-out','--color','EBE6EC');self.assertNotEqual(r.returncode,0);self.assertIn('色彩标记',r.stderr)
        cicp_info=PngImagePlugin.PngInfo();cicp_info.add(b'cICP',bytes([1,13,0,1]));cicp=self.p/'cicp.png'
        with Image.open(self.img) as im:im.save(cicp,pnginfo=cicp_info)
        r=self.run_tool('mask','--image',cicp,'--region',self.region,'--out',self.p/'cicp-out','--color','EBE6EC');self.assertNotEqual(r.returncode,0);self.assertIn('cICP',r.stderr)
        gray=self.p/'gray.png';Image.open(self.img).convert('L').save(gray)
        r=self.run_tool('mask','--image',gray,'--region',self.region,'--out',self.p/'gray-out','--color','EBE6EC');self.assertNotEqual(r.returncode,0);self.assertIn('色彩模式',r.stderr)

if __name__=='__main__':unittest.main()

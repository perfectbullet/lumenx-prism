"""CPU-only execution checks; no Torch model or GPU is loaded.

Can also run in an array-enabled environment independently of Prism/FastAPI.
"""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from contextlib import nullcontext
from types import SimpleNamespace
import pytest

np=pytest.importorskip('numpy')
pytest.importorskip('scipy')
from PIL import Image
spec=importlib.util.spec_from_file_location('auto_control',Path(__file__).parents[1]/'src/lumenx_prism/idv2v_auto_prepare.py')
auto=importlib.util.module_from_spec(spec);spec.loader.exec_module(auto)

@pytest.mark.parametrize('empty',[False,True])
def test_area_cleanup_cfr_padding_and_receipt(tmp_path,monkeypatch,empty):
    opts={'min_area_ratio':.005,'max_area_ratio':.95,'top_n':1}
    large=np.zeros((160,96),dtype=bool);large[20:140,10:65]=True
    small=np.zeros_like(large);small[100:120,75:90]=True
    union,selected=auto.select_masks([{'segmentation':small},{'segmentation':large}],large.shape,opts)
    assert len(selected)==1 and selected[0]['area']==int(large.sum())
    assert union[50,40] and not union[110,80]
    class Generator:
        def generate(self,rgb):
            assert rgb.shape==(160,96,3)
            return [] if empty else [{'segmentation':large},{'segmentation':small}]
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(inference_mode=nullcontext,autocast=lambda *a,**kw:nullcontext(),bfloat16='bf16'))
    monkeypatch.setitem(sys.modules,'sam2',SimpleNamespace())
    monkeypatch.setitem(sys.modules,'sam2.build_sam',SimpleNamespace(build_sam2=lambda *a:None))
    monkeypatch.setitem(sys.modules,'sam2.automatic_mask_generator',SimpleNamespace(SAM2AutomaticMaskGenerator=lambda _:Generator()))
    source=tmp_path/'source.mp4'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=blue:s=96x160:r=24','-frames:v','17','-c:v','libx264','-pix_fmt','yuv420p',str(source)],check=True)
    checkpoint=tmp_path/'checkpoint.pt';checkpoint.write_bytes(b'test')
    g={'resized_width':96,'resized_height':160,'width':96,'height':192,'left':0,'top':16}
    auto.atomic(tmp_path/'input.json',{'source_path':str(source),'source_sha256':auto.sha(source),'sam_checkpoint':str(checkpoint),'sam_checkpoint_sha256':auto.sha(checkpoint),'geometry':g,'target_fps':25,'sam_config':'mock','fingerprint':'auto-test',**opts})
    if empty:
        with pytest.raises(ValueError,match='abnormal_mask'):auto.run(tmp_path)
        assert json.loads((tmp_path/'receipt.json').read_text())['state']=='failed'
    else:
        auto.run(tmp_path)
        manifest=json.loads((tmp_path/'manifest.json').read_text())
        assert manifest['frame_count']==18 and manifest['selection']['semantic_person_detection'] is False
        assert len(manifest['selection']['frames'])==18 and len(manifest['selection']['frames'][0]['regions'])==1
        image=np.asarray(Image.open(tmp_path/'control/000000.png'))
        original=np.asarray(Image.open(tmp_path/'source_frames/000000.png'))
        assert (image[0]==128).all() and (image[66,40]==original[66,40]).all()
        assert (image[170,80]==128).all()
        assert json.loads((tmp_path/'receipt.json').read_text())['state']=='completed'

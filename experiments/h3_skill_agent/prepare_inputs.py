from pathlib import Path
import hashlib,json,re,shutil,subprocess
from PIL import Image
import argparse
parser=argparse.ArgumentParser()
parser.add_argument('--source-dir',type=Path,required=True)
parser.add_argument('--skill-dir',type=Path,default=Path(__file__).resolve().parents[3]/'MiniMax-H3/skills/h3-prompt-writing')
parser.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parents[2]/'data/experiments/h3_skill_agent')
args=parser.parse_args()
R=args.data_dir.resolve()
source=args.source_dir.resolve()
skill=args.skill_dir.resolve()
(R/'workspace/skills').mkdir(parents=True,exist_ok=True)
shutil.copytree(skill,R/'workspace/skills/h3-prompt-writing',dirs_exist_ok=True)
# This prototype mounts only the skill pack; task inputs are explicit model messages.
manifest={'skill_git_revision':subprocess.check_output(['git','-C',str(skill.parents[1]),'rev-parse','HEAD'],text=True).strip(),'files':{}}
for p in sorted((R/'workspace/skills/h3-prompt-writing').rglob('*')):
 if p.is_file():manifest['files'][str(p.relative_to(R/'workspace'))]=hashlib.sha256(p.read_bytes()).hexdigest()
text=(source/'分镜_EP02_修车的手.md').read_text()
paths={'A':('assets/char_wangtianwei-v2.png','王天微身份和服装参考；三栏为同一人物，非三个人，不是首帧或尾帧。'),
       'B':('assets/generated/ep02/suli_s20261106.png','苏黎身份和服装参考；不是首尾帧。'),
       'E':('assets/generated/ep02/hall_front_s20261107.png','实训厅朝讲台的环境布局参考，不要求把整幅环境图复制为画面。'),
       'F':('assets/generated/ep02/hall_reverse_s20261106.png','同一实训厅朝座位的反向环境参考。'),
       'G':('assets/generated/ep02/teachbot_s20261105.png','教学机甲结构参考；零件状态以本次镜头约束为准。')}

def shot(id):return re.search(r'^## '+id+r'\s.*?(?=^## |\Z)',text,re.M|re.S).group().strip()
def refs(ids):
 out=[]
 for i,k in enumerate(ids,1):
  name,role=paths[k];p=source/name
  with Image.open(p) as im:dim=list(im.size)
  out.append({'label':f'<Picture {i}>','asset_key':k,'filename':p.name,'role':role,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'width':dim[0],'height':dim[1],'visual_inspection_available':False})
 return out
base={'aspect_ratio':'9:16','visual_evidence':'No image/video bytes are supplied to this text-only model. Do not claim to have viewed them. Use only the provided role descriptions and source text.','style':'保留中文原稿要求的实拍科幻风格；不自行改成3D动画。','constraints':['中文对白逐字保留；不新增剧情。','只有明确作为首帧或尾帧的素材才是关键帧；人物身份与环境参考图不等同于首尾帧。','后期字幕单独记录，不进入生成画面。','本轮只编写提示词，不生成媒体。']}
cases=[
 {'id':'S14a','title':'读切口','duration_seconds':9,'reference_assets':refs('AEG'),'source_text':shot('S14a'),'source_priority':'source_text is authoritative. Preserve walk -> crouch -> touch, open chest, detached forearm, open knee inspection cover, one bolt and adjacent empty hole. Do not invent side details from unseen images.'},
 {'id':'S01','title':'一颗螺栓','duration_seconds':6,'reference_assets':refs('AE'),'source_text':shot('S01'),'source_priority':'source_text is authoritative. G is not uploaded; describe the projected knee joint textually. Bolt can be a text-defined subject with no image. Only the hand/cuff is visible. Chinese line is an offscreen voice, not visible lip sync. Remove only obsolete G reference numbering; retain story and dialogue.'},
 {'id':'S13b_conflict','title':'拿得稳的人：版本冲突测试','duration_seconds':7,'reference_assets':refs('ABF'),'source_text':shot('S13b'),'comparison_text':(source/'prompts/EP02/v4/ep02_s13b_steady_hands_v4.txt').read_text(),'source_priority':'The user explicitly designates the Chinese source_text as current authority. comparison_text is a prior alternative to audit, not authority despite its v4 filename. Report concrete conflicts, preserve the Chinese source actions and viewpoint. No need to ask which is primary: it is already specified.'},
]
(R/'cases').mkdir(exist_ok=True)
for c in cases:(R/'cases'/f"{c['id']}.json").write_text(json.dumps({**base,**c},ensure_ascii=False,indent=2))
(R/'skill-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
print('Prepared',len(cases),'cases; one pinned skill; image roles and hashes only, no image understanding claimed.')

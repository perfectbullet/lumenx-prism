"""Import explicit local video fixtures into Prism's own media and MongoDB.

No model execution, model settings changes, or imports from sibling Python packages.
Repeat imports preserve human edits; videos/images are addressed by content hashes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from dotenv import load_dotenv
from lumenx_prism.history import MongoHistory
from lumenx_prism.media import MediaStore
from lumenx_prism.video_media import put_video
from lumenx_prism.video_test_cases import VideoTestCases

TITLES = {'cover_eyes': '遮脸与表情', 'music_band': '多人演唱与乐器', 'two_sitting_woman': '双人坐姿互动',
          'man_dancing': '人物动作与手势', 'spirit_girl': 'S12原始整片', 'woman_phone': '接电话与转头',
          'suits': '多人交谈', 'skateboard': '人物与滑板', 'woman_coffee': '喝咖啡与手脸交互',
          'woman_dancing': '人物手势与饰品', 'two_women_spotlight': '双人互动与首尾约束'}
CATEGORIES = {'restylization': '整体风格迁移', 'non_aligned_keyframe': '不完美关键帧',
              'longer_video': '连续长镜头', 'first_last_frame': '首尾关键帧', 'relighting': '重打光'}
H_STYLES = ['AFK Arena','维多利亚','丁托列托','迭戈·里维拉','Atompunk','Q版动漫','后印象派',
            '极简设计','Cookie Run','彩色玻璃','拼贴','建筑速写']
W_STYLES = ['Tasha Tudor','后印象派','橡皮管动画','Low-poly 3D','马蒂斯','新表现主义',
            'Synchromism','Jeffrey Catherine Jones','Warframe','未标注风格']


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prompt_drafts(description, *, relighting=False):
    change = ('Change illumination only, following <Picture 1>; retain the scene contents.' if relighting else
              'Restyle <Video 1> to match the appearance and visual style of <Picture 1>.')
    remake = ('subject_definitions:\n<Video 1> supplies the source performance, motion, framing and timing.\n'
              '<Picture 1> is the target edited first frame, supplying the desired appearance.\n\n'
              'summary:\n[video editing] '+change+'\n\n'
              'retention_analysis:\nPreserve source identities, person count, expressions, gaze, mouth timing, '
              'body movement, camera motion and occlusion. Do not add people or unrelated objects.\n\n'
              'detailed_description:\n'+description+'\n\n'
              'overall_soundscape:\nRetain the source soundtrack when present; do not invent speech.\n\n'
              'non_diegetic_music:\nDo not add music.\n')
    return {'idv2v': description, 'remake': remake, 'ltx': description}


def metadata(path):
    data = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-show_format',
                                               '-of', 'json', str(path)]))
    stream = next(s for s in data['streams'] if s['codec_type'] == 'video')
    return {'frame_count': int(stream['nb_frames']) if stream.get('nb_frames', '').isdigit() else None,
            'video_duration_seconds': float(stream.get('duration') or data['format']['duration']),
            'container_duration_seconds': float(data['format']['duration'])}


class Importer:
    def __init__(self, cases, media):
        self.cases, self.media = cases, media

    def video(self, path):
        # One managed copy per byte-identical file, including shared source clips.
        digest = sha(path)
        from uuid import uuid5, NAMESPACE_URL
        media_id = str(uuid5(NAMESPACE_URL, f'prism:video:None:video-test-fixture:{digest}'))
        existing = self.media.collection.find_one({'_id': media_id})
        if existing:
            self.media.read_verified(media_id)
            result = self.media.public(existing)
        else:
            result = put_video(self.media, path.read_bytes(), None, 'video-test-fixture')
        return {**result, **metadata(path)}

    def image(self, path):
        return self.media.put(path.read_bytes(), artifact_key='video-test-image')

    def first(self, path):
        digest = sha(path)
        key = 'video-test-first:' + digest
        # Avoid decoding again on repeated imports; image identity still includes the bytes.
        existing = self.media.collection.find_one({'video_test_first_sha256': digest})
        if existing:
            self.media.get(existing['id'])
            return self.media.public(existing)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'first.png'
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-frames:v', '1', str(output)],
                           check=True, capture_output=True, timeout=60)
            row = self.media.put(output.read_bytes(), artifact_key=key)
        self.media.collection.update_one({'_id': row['id']}, {'$set': {'video_test_first_sha256': digest}})
        return row

    def seed(self, key, **data):
        # Skip media work as well as case writes when the case has already been imported.
        return self.cases.seed(key, **data)

    def imported(self, key):
        return self.cases.collection.find_one({'key': key}) is not None

    def add_idv2v(self, root):
        for order, source in enumerate(sorted(root.glob('*/*/source.mp4'))):
            folder = source.parent
            relative = folder.relative_to(root)
            category, name = relative.parts
            key = 'idv2v:' + relative.as_posix()
            if self.imported(key): continue
            original = (folder / 'prompt.txt').read_text(encoding='utf-8')
            ref = folder / 'stylized_first_frame.png'
            references = [{'label': '原样例风格首帧', 'role': 'first_frame', 'media': self.image(ref)}] if ref.exists() else []
            for extra in sorted((folder / 'keyframes').glob('*.png')):
                references.append({'label': f'第{extra.stem}帧目标', 'role': 'keyframe',
                                   'frame_index': int(extra.stem), 'media': self.image(extra)})
            demonstrations = []
            if (folder / 'generated.mp4').exists():
                demonstrations.append({'label': '随项目提供的演示结果', 'media': self.video(folder / 'generated.mp4'),
                                       'note': '演示参考，未作为当前部署同条件实测或标准答案。'})
            media = self.video(source)
            notes = ['各模型提示词为准备稿，需人工核对；原始提示词保持不变。']
            suite = 'basic' if category == 'restylization' and name != 'spirit_girl' else 'extended'
            if name == 'spirit_girl':
                suite = 'integration'
                notes.append('与根目录S12为同一原片；基本测试使用独立五镜头，不重复计算素材数量。')
            if category == 'relighting':
                notes.append('原片与restylization同名案例重复，但参考图/提示词及修改范围不同；不计为独立素材。')
            if category == 'longer_video': notes.append('这是连续长镜头；若截取中段，需重新准备对应首帧并调整提示词时间描述。')
            if category == 'non_aligned_keyframe': notes.append('故意使用不完美关键帧，不以普通对齐首帧的条件评分；建议另备对齐图作A/B。')
            if category == 'first_last_frame': notes.append('含额外末帧条件；必须区分单首帧与多关键帧测试。')
            if abs(media['container_duration_seconds'] - media['video_duration_seconds']) > .05:
                notes.append('音轨/容器时长与画面时长不同，后续按视频时间轴裁回音轨。')
            goal = ('仅改变光照，保持人物和场景内容。' if category == 'relighting'
                    else '将外观、场景或画风调整为参考首帧及原始提示词所描述的目标；具体允许变化范围待检查。')
            self.seed(key, title=f"{TITLES.get(name,name)} · {CATEGORIES[category]}", project='idv2v',
                      category=category, suite=suite, sort_order=100+order, source_media=media,
                      source_sha256=media['sha256'], first_frame=self.first(source), references=references,
                      demonstrations=demonstrations, original_prompt=original,
                      original_prompt_sha256=hashlib.sha256(original.encode()).hexdigest(),
                      prompts=prompt_drafts(original, relighting=category == 'relighting'), goal=goal,
                      preserve='人物身份、人数、动作和表情节奏、镜头运动与原片时长；具体背景/服装保留范围需结合原始任务检查。',
                      provenance={'type': 'project_fixture', 'project': 'ID-V2V', 'relative_path': relative.as_posix(),
                                  'source_path': str(source), 'reference_path': str(ref),
                                  'prompt_path': str(folder / 'prompt.txt')}, notes=notes)

    def add_telestyle(self, root):
        for number, title in [(1, '电脑操作与条纹服装'), (2, '双人互动与身体姿态'), (3, '化妆、镜子与手脸交互')]:
            key = f'telestyle:example:{number}'
            if self.imported(key): continue
            source = root / ('example' if number < 3 else 'videos') / (f'{number}.mp4' if number < 3 else '3-0.mp4')
            references = []
            if number < 3:
                for index, path in enumerate(sorted((root / 'example').glob(f'{number}-*.png'))):
                    references.append({'label': '原示例目标首帧' if index == 0 else '替代目标首帧（非本轮目标）',
                                       'role': 'first_frame' if index == 0 else 'alternative_first_frame', 'media': self.image(path)})
            demos = [{'label': p.stem+' 风格演示', 'media': self.video(p), 'note': '展示视频；与输入的尺寸/帧数可能不同，不能视为逐帧标准答案。'}
                     for p in sorted((root / 'videos').glob(f'{number}-*.mp4')) if p.name != f'{number}-0.mp4']
            media = self.video(source)
            descriptions = {
                1: 'The man operates a computer in the same interior as the source video. Match the painterly appearance of the target first frame while preserving his identity, striped shirt, hand movement, computer and composition.',
                2: 'The two people retain their source poses, interaction and positions in the studio. Match the stylized character appearance of the target first frame. Keep the same people, body movement, occlusion and scene layout.',
                3: 'The woman applies makeup while holding a mirror. Keep her identity, hand and face interaction, mirror, hair and clothing. The target visual style still needs an approved edited first frame.'}
            self.seed(key, title=title+' · TeleStyle', project='telestyle', category='restylization',
                      suite='basic' if number < 3 else 'extended', sort_order=200+number,
                      source_media=media, source_sha256=media['sha256'], first_frame=self.first(source),
                      references=references, demonstrations=demos, original_prompt='', original_prompt_sha256=None,
                      prompts=prompt_drafts(descriptions[number]), goal='向目标首帧的画风转换；需确认具体风格与允许修改范围。',
                      preserve='人物、动作、表情节奏、物体交互及镜头构图；衣服纹样和背景保留要求待检查。',
                      provenance={'type': 'project_fixture', 'project': 'TeleStyle', 'source_path': str(source),
                                  'relative_path': str(source.relative_to(root))},
                      notes=['TeleStyle Video使用固定文本嵌入，无逐例文本输入；其他模型提示词待适配。',
                             '各模型文本为人工可改的准备稿，尚未通过模型运行验证。原片10fps；不将重采样当作新增真实运动。',
                             '长素材先确认测试区间；截取中段需要新的对应目标首帧。' if number != 2 else '原片34帧，示例结果33帧，评测前需明确帧数对齐。'])
        for prefix, styles in [('h', H_STYLES), ('w', W_STYLES)]:
            for index, style in enumerate(styles, 1):
                key = f'telestyle:showcase:{prefix}-{index}'
                if self.imported(key): continue
                path = root / 'videos' / f'{prefix}-{index}.mp4'
                self.seed(key, title=f'{prefix}-{index} · {style}', project='telestyle', category='style_showcase',
                          suite='showcase', sort_order=300+(0 if prefix=='h' else 20)+index,
                          source_media=None, source_sha256=None, first_frame=None, references=[],
                          demonstrations=[{'label': '原片与结果并排展示', 'media': self.video(path),
                                           'note': '整幅不是独立原片；需找回原始输入，不能按拼接画幅计入画幅多样性。'}],
                          original_prompt='', original_prompt_sha256=None, prompts={'idv2v':'','remake':'','ltx':''},
                          goal=f'可研究{style}风格，独立输入与目标首帧待整理。', preserve='',
                          provenance={'type':'project_showcase','source_path':str(path),'style_label_source':'index.html' if key != 'telestyle:showcase:w-10' else 'unverified'},
                          notes=['作为待整理素材，不是已准备完成的用例，不启动推理。'])

    def add_s12(self, source, reference_root, cache):
        ranges = [(0,49),(49,125),(125,194),(194,310),(310,345)]
        parent_sha = sha(source)
        for index, (start, end) in enumerate(ranges):
            key = f's12:shot:{index+1:02d}'
            if self.imported(key): continue
            target = cache / f's12-shot{index+1:02d}.mp4'
            target.parent.mkdir(parents=True, exist_ok=True)
            # Preserve native canvas and fps. Frame intervals are right-open.
            subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(source),'-filter_complex',
                f'[0:v]trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS[v];[0:a]atrim=start={start/24}:end={end/24},asetpts=PTS-STARTPTS[a]',
                '-map','[v]','-map','[a]','-c:v','libx264','-preset','fast','-crf','18','-pix_fmt','yuv420p',
                '-c:a','aac','-movflags','+faststart',str(target)],check=True,capture_output=True,timeout=120)
            media = self.video(target)
            if media['frame_count'] != end-start: raise ValueError('S12 frame count mismatch')
            ref = reference_root / f'shot{index}' / 'stylized_first_frame.png'
            refs = [{'label':'历史已采用的S12镜头首帧（本轮待检查）','role':'first_frame','media':self.image(ref)}] if ref.exists() else []
            self.seed(key,title=f'S12 · 镜头{index+1}',project='s12',category='restylization',suite='basic',sort_order=index,
                      source_media=media,source_sha256=media['sha256'],first_frame=self.first(target),references=refs,
                      demonstrations=[],original_prompt='',original_prompt_sha256=None,
                      prompts=prompt_drafts('Restyle this industrial-workshop shot into the cool blue-gray 2D cel-shaded anime appearance of the target first frame. Preserve the source people, identities, hairstyles, clothing, expressions, gaze, mouth timing, body motion, camera framing and occlusion. Keep the workshop layout, original duration and lighting direction consistent. No new people, props or text.'),
                      goal='将当前镜头转为已确认的冷色工业赛璐璐动漫画风。',
                      preserve='保留本镜头人物身份、人数、发型服装、动作、嘴形节奏、构图、镜头运动与时长。',
                      provenance={'type':'derived_clip','parent_source_sha256':parent_sha,'source_path':str(source),
                                  'start_frame':start,'end_frame_exclusive':end,'fps':'24/1',
                                  'transformation':'按镜头切分并H.264重编码，原生768×1344画幅；未补帧、插帧或调整fps'},
                      notes=['旧风格首帧480×832；本轮原片保留768×1344，模型适配时需明确比例处理，不静默拉伸。',
                             '历史通过不自动等于本轮准备完成，需重新检查输入与提示词。'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--idv2v-root',type=Path,default=Path('/home/zj/aigc/ID-V2V/test_samples'))
    parser.add_argument('--telestyle-root',type=Path,default=Path('/home/zj/aigc/TeleStyle/assets'))
    parser.add_argument('--s12-references',type=Path,default=Path('data/video-test-import/s12-references'))
    parser.add_argument('--apply',action='store_true',help='Write Prism-owned media and fixture collection')
    args=parser.parse_args()
    if not args.apply:
        print(json.dumps({'idv2v_cases':len(list(args.idv2v_root.glob('*/*/source.mp4'))),
                          'telestyle_cases':3,'telestyle_showcases':22,'s12_shots':5,
                          'mode':'inventory_only'},ensure_ascii=False));return
    load_dotenv(Path(__file__).resolve().parents[1]/'.env')
    repo=MongoHistory(os.environ['PRISM_MONGODB_URI'],os.getenv('PRISM_MONGODB_DATABASE','lumenx_prism'))
    try:
        db=repo.client['lumenx_prism'];cases=VideoTestCases(db);cases.indexes();imp=Importer(cases,MediaStore(db))
        imp.add_idv2v(args.idv2v_root);print('IDV2V_IMPORTED',flush=True)
        imp.add_telestyle(args.telestyle_root);print('TELESTYLE_IMPORTED',flush=True)
        imp.add_s12(args.idv2v_root/'精神小妹在末日修机EP2S12.mp4',args.s12_references,Path('data/video-test-import/clips'))
        print(json.dumps({'total':cases.collection.count_documents({}), 'by_project':{
            p:cases.collection.count_documents({'project':p}) for p in ('idv2v','telestyle','s12')}},ensure_ascii=False))
    finally:repo.close()


if __name__=='__main__': main()

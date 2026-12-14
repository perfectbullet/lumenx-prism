"""One ordered navigation contract for all Prism consoles and Swagger UI."""
from html import escape
import re


TOOL_LINKS = (
    ('/tools/works', '作品库'),
    ('/tools/assets', '作品素材库'),
    ('/tools/scripts', '剧本制作规划'),
    ('/tools/entities', '素材提取'),
    ('/tools/images', '图像制作台'),
    ('/tools/prompt-images', '提示词生图'),
    ('/tools/video-frames', '视频抽帧与切分'),
    ('/tools/video-test-cases', '视频测试用例'),
    ('/tools/video-style-library', '风格样例库'),
    ('/tools/video-style-transfer', 'TeleStyle 视频风格迁移'),
    ('/tools/idv2v-video', 'ID-V2V 视频生成'),
    ('/tools/idv2v-mask-test', 'SAM3 蒙版测试'),
    ('/tools/remake-video', 'Remake 视频生成'),
    ('/tools/video-compare', '视频生成对比'),
    ('/tools/storyboards', '分镜制作台'),
    ('/tools/videos', '视频制作台'),
    ('/tools/h3-t2v', 'T2V'),
    ('/tools/h3-fl2va', 'FL2VA'),
    ('/tools/h3-ref2va', 'Ref2VA'),
    ('/tools/h3-ref2va-v1', 'Ref2VA 旧版'),
    ('/tools/identity-detection', '人物一致性检测'),
    ('/tools/identity-calibration', '人物一致性校准'),
    ('/tools/merges', '视频合并'),
    ('/tools/comfyui', 'ComfyUI 任务管理'),
    ('/tools/models', '模型配置'),
    ('/docs', '接口文档'),
)


def navigation_html(active_path=None):
    links = ''.join(f'<a href="{escape(path)}"' + (' aria-current="page"' if path == active_path else '')
                    + f'>{escape(label)}</a>' for path, label in TOOL_LINKS)
    return '<nav aria-label="制作工具" data-prism-navigation>' + links + '</nav>'


def with_tool_navigation(html, *, swagger=False, active_path=None):
    nav = navigation_html(active_path)
    if swagger:
        header = '<header class="page-header prism-docs-header"><div><div class="eyebrow">LUMENX PRISM / API</div><h1>接口文档</h1></div>' + nav + '</header>'
        html = html.replace('<body>', '<body>' + header, 1)
    else:
        # Only replace the main header nav; leave in-page tabs and controls intact.
        header = re.search(r'<header\b[^>]*>.*?</header>', html, flags=re.S)
        if header is None:
            raise ValueError('Console page is missing its main header')
        updated, count = re.subn(r'<nav\b[^>]*>.*?</nav>', lambda _: nav, header.group(), count=1, flags=re.S)
        if count != 1:
            raise ValueError('Console page is missing its header navigation')
        html = html[:header.start()] + updated + html[header.end():]
    assets = ('<link rel="stylesheet" href="/static/tool-navigation.css?v=20261110">'
              '<script defer src="/static/tool-navigation.js?v=20261110"></script>')
    return html.replace('</head>', assets + '</head>', 1)

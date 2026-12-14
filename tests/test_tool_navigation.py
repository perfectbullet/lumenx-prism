"""Keep every console, root alias, and Swagger on the same user-defined menu."""
from html.parser import HTMLParser

from fastapi.testclient import TestClient
import pytest

from lumenx_prism.api import app


EXPECTED = [
    ('/tools/works', '作品库'), ('/tools/assets', '作品素材库'),
    ('/tools/scripts', '剧本制作规划'), ('/tools/entities', '素材提取'),
    ('/tools/images', '图像制作台'), ('/tools/prompt-images', '提示词生图'),
    ('/tools/video-frames', '视频抽帧与切分'),
    ('/tools/video-test-cases', '视频测试用例'),
    ('/tools/video-style-library', '风格样例库'),
    ('/tools/video-style-transfer', 'TeleStyle 视频风格迁移'),
    ('/tools/idv2v-video', 'ID-V2V 视频生成'),
    ('/tools/idv2v-mask-test', 'SAM3 蒙版测试'),
    ('/tools/remake-video', 'Remake 视频生成'),
    ('/tools/video-compare', '视频生成对比'),
    ('/tools/storyboards', '分镜制作台'), ('/tools/videos', '视频制作台'),
    ('/tools/h3-t2v', 'T2V'), ('/tools/h3-fl2va', 'FL2VA'),
    ('/tools/h3-ref2va', 'Ref2VA'), ('/tools/h3-ref2va-v1', 'Ref2VA 旧版'),
    ('/tools/identity-detection', '人物一致性检测'),
    ('/tools/identity-calibration', '人物一致性校准'), ('/tools/merges', '视频合并'),
    ('/tools/comfyui', 'ComfyUI 任务管理'), ('/tools/models', '模型配置'), ('/docs', '接口文档'),
]


class Menu(HTMLParser):
    def __init__(self):
        super().__init__(); self.active=False; self.href=None; self.links=[]; self.count=0

    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        if tag=='nav' and 'data-prism-navigation' in attrs:
            self.active=True; self.count+=1
        if self.active and tag=='a':
            self.href=attrs['href']; self.label=''

    def handle_data(self, data):
        if self.active and self.href:self.label+=data

    def handle_endtag(self, tag):
        if self.active and tag=='a':
            self.links.append((self.href,self.label));self.href=None
        if tag=='nav':self.active=False


@pytest.mark.parametrize('auth', ['true', 'false'])
@pytest.mark.parametrize('path', ['/', *[path for path,_ in EXPECTED]])
def test_menu_complete_and_ordered(monkeypatch, path, auth):
    monkeypatch.setenv('PRISM_SERVICE_AUTH_ENABLED',auth)
    with TestClient(app) as client:
        response=client.get(path)
    assert response.status_code==200
    parser=Menu();parser.feed(response.text)
    assert parser.count==1
    assert parser.links==EXPECTED
    assert '/static/tool-navigation.css?v=20261110' in response.text
    assert response.headers['cache-control']=='no-store'
    if path=='/docs':
        assert 'SwaggerUIBundle' in response.text
        assert '/openapi.json' in response.text


def test_header_replacement_preserves_secondary_tabs():
    from lumenx_prism.tool_navigation import with_tool_navigation
    html='<html><head></head><body><header><h1>Test</h1><nav>old</nav></header><nav id="tabs">keep</nav></body></html>'
    result=with_tool_navigation(html)
    assert '<nav id="tabs">keep</nav>' in result
    assert '<h1>Test</h1>' in result

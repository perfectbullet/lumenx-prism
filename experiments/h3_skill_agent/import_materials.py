"""Copy explicit script/prompt/image materials into ignored experiment data."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir', type=Path, required=True)
    args = parser.parse_args()
    source = args.source_dir.resolve()
    target = PROJECT / 'data/experiments/h3_skill_agent/materials'
    selected = []
    for name in ['精神小妹也要修机甲_剧本.md', '分镜_EP01_精神小妹也要修机甲.md',
                 '分镜_EP02_修车的手.md', '素材管理规范.md', '工作流_竖屏短剧生产.md']:
        selected.append(source / name)
    for folder, suffixes in [('assets', {'.png', '.jpg', '.jpeg', '.webp'}),
                             ('prompts', {'.txt', '.md', '.html'})]:
        selected.extend(p for p in (source / folder).rglob('*')
                        if p.is_file() and p.suffix.lower() in suffixes)
    records = []
    for path in sorted(selected):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'Expected regular source file: {path.name}')
        relative = path.relative_to(source)
        destination = target / relative
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if destination.exists() and hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
            raise ValueError(f'Existing material differs; refusing to overwrite: {relative}')
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            shutil.copy2(path, destination)
        assert hashlib.sha256(destination.read_bytes()).hexdigest() == digest
        records.append({'path': str(relative), 'sha256': digest, 'size_bytes': path.stat().st_size})
    manifest = {'source': str(source), 'files': records,
                'note': 'Explicit scripts, prompts and images only. No credentials, configuration scripts, generated videos or model weights.'}
    (target / 'materials-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(json.dumps({'files': len(records), 'bytes': sum(r['size_bytes'] for r in records), 'directory': str(target)}, ensure_ascii=False))

if __name__ == '__main__':
    main()

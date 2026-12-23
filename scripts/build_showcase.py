"""Build the same single-SCO activities used on Pages as portable SCORM 2004 courses."""
import html
import json
import sys
from pathlib import Path

from build_original_library import ROOT, scorm_archive


def build(output, data):
    output.mkdir(parents=True, exist_ok=True)
    source = ROOT / 'frontend/demo/showcase'
    for course in data['cases']:
        for locale, title in course['title'].items():
            name = f"{course['slug']}-{locale}"
            files = {
                'index.html': f'''<!doctype html><html lang="{locale}"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title><link rel="stylesheet" href="player.css"></head>
<body><main id="lesson"></main><script src="player.js"></script>
<script src="course.js"></script><script src="launch.js"></script></body></html>''',
                'cover.svg': (ROOT / 'frontend/public/covers' / (course['cover'] + '.svg')).read_bytes(),
                'player.css': (source / 'player.css').read_bytes(),
                'player.js': data['player'],
                'course.js': 'const course = ' + json.dumps(course, ensure_ascii=False) + ';\n',
                'launch.js': (source / 'launch.js').read_bytes(),
                'LICENSE.txt': (ROOT / 'LICENSE').read_bytes(),
            }
            activity = {'id': 'CASE-' + name, 'title': title, 'lessons': [],
                        'launch_data': 'training:retry-on-completion'}
            scorm_archive(output / (name + '.zip'), activity, files, passing_score=None)


if __name__ == '__main__':
    build(Path(sys.argv[1]), json.load(sys.stdin))

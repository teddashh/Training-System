"""Build Pillow's fixed ImageMath extension until a patched wheel is available.

Remove this backport and restore plain pip-audit when updating the Pillow pin.
Upstream change: python-pillow/Pillow@f1d7ae17507a9131ee5f7599dd045a6ef4d40e08.
Build in a disposable Python 3.13 Linux environment before starting any app.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
from importlib.util import find_spec
from pathlib import Path
from urllib.request import urlopen

SOURCE = ('https://files.pythonhosted.org/packages/ce/a4/'
          '9cc30690a394a8305e8be4c9036aa16d0dfddadd09079860b582f562496d/pillow-13.0.0.tar.gz')
DIGEST = 'cdcd1ba258178f7356d74170c9a81ba4eab6a5d55748bc402a5a2a6fe6be3510'
FIXED = 'e24dd3d0b4a2a870d272dd8359fbbba3ddbfbd5a0d4ec3b22d31adb861c01280'
# The four operator definitions from the upstream fix (Pillow license).
OPERATORS = rb'''#define DIV_I(type, v1, v2) \
    ((v2) == 0) ? 0 : ((v2) == -1 && (v1) == INT32_MIN) ? INT32_MIN : (v1) / (v2)
#define DIV_F(type, v1, v2) ((v2) == 0.0F) ? 0.0F : (v1) / (v2)

#define MOD_I(type, v1, v2) ((v2) == 0 || (v2) == -1) ? 0 : (v1) % (v2)
#define MOD_F(type, v1, v2) ((v2) == 0.0F) ? 0.0F : fmod((v1), (v2))

'''
CVE = 'CVE-2026-137940'


def require_only_backport(dependencies, pins):
    checked = {d['name']: d.get('version') for d in dependencies if 'skip_reason' not in d}
    if len(dependencies) != len(pins) or checked != pins:
        sys.exit('Dependency audit did not cover the entire lockfile')
    issues = [(d['name'], d['version'], v['id'], v['fix_versions']) for d in dependencies for v in d['vulns']]
    if issues != [('pillow', '13.0.0', CVE, [])]:
        sys.exit(f'New advisory or release. Revisit the ImageMath backport. Findings: {issues}')


def install(work):
    from PIL import __version__

    if __version__ != '13.0.0' or sys.platform != 'linux' or sys.prefix == sys.base_prefix:
        sys.exit('Use an isolated Linux virtual environment with Pillow 13.0.0')
    archive = work / 'source.tar.gz'
    with urlopen(SOURCE, timeout=90) as response, archive.open('wb') as output:
        output.write(response.read(50_000_000))
    with archive.open('rb') as raw:
        if hashlib.file_digest(raw, 'sha256').hexdigest() != DIGEST:
            sys.exit('Pillow source checksum mismatch')
    with tarfile.open(archive) as bundle:
        bundle.extractall(work, members=(f for f in bundle if f.name.startswith('pillow-13.0.0/src/')),
                          filter='data')
    src = work / 'pillow-13.0.0/src/_imagingmath.c'
    data = src.read_bytes()
    patched = data[:data.index(b'#define DIV_I(')] + OPERATORS + data[data.index(b'static int\npowi'):]
    if hashlib.sha256(patched).hexdigest() != FIXED:
        sys.exit('Unexpected ImageMath source after patching')
    src.write_bytes(patched)
    dest = Path(find_spec('PIL._imagingmath').origin).resolve()
    if not dest.is_relative_to(Path(sys.prefix).resolve()):
        sys.exit('Refusing to write outside the virtual environment')
    # The staged extension must load and pass in its own process before replacement.
    with tempfile.TemporaryDirectory(dir=dest.parent) as staging:
        candidate = Path(staging) / dest.name
        subprocess.run(['cc', '-shared', '-O2', '-fPIC', '-I' + sysconfig.get_path('include'),
                        str(src), '-lm', '-o', str(candidate)], check=True)
        subprocess.run([sys.executable, '-I', '-c', """
import sys, PIL
PIL.__path__.insert(0, sys.argv[1])
from PIL import Image, ImageMath, _imagingmath
if _imagingmath.__file__ != sys.argv[2]:
    raise RuntimeError('Wrong module')
a = Image.new('I', (3, 1))
a.putdata([-2147483648, 21, 15])
b = Image.new('I', (3, 1))
b.putdata([-1, 4, 0])
for fn, expected in [(lambda x: x['a']/x['b'], [-2147483648, 5, 0]),
                     (lambda x: x['a']%x['b'], [0, 1, 0])]:
    result = ImageMath.lambda_eval(fn, a=a, b=b)
    if [result.getpixel((i, 0)) for i in range(3)] != expected:
        raise RuntimeError('ImageMath verification failed')
""", staging, str(candidate)], check=True)
        os.replace(candidate, dest)
    print(f'Applied and verified upstream ImageMath fix for {CVE}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit', type=Path, help='Also audit all pinned dependencies with pip-audit')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        install(Path(tmp))
    if args.audit:
        pins = dict(line.split('==') for line in args.audit.read_text().splitlines()
                    if line.strip() and not line.lstrip().startswith('#'))
        report = subprocess.run([sys.executable, '-m', 'pip_audit', '-r', str(args.audit),
                                 '--no-deps', '--disable-pip', '-f', 'json'], check=False, stdout=subprocess.PIPE)
        if report.returncode not in (0, 1):
            sys.exit(report.returncode)
        require_only_backport(json.loads(report.stdout)['dependencies'], pins)
        print(f'Audited {len(pins)} pins. One verified backport, no other findings.')


if __name__ == '__main__':
    main()

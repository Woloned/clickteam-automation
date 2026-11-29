"""Create a source distribution using an explicit list; never bundle local games."""
import hashlib
import sys
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tool'))
from cftool import RELEASE_NAME, VERSION

FILES = (
    'LICENSE', 'README.md', 'requirements.txt',
    'requirements-dev.txt', '.gitignore', 'cftool.cmd',
    'scripts/build_release.py', 'tests/test_cli.py', 'tests/test_release.py',
    'tool/cftool.py', 'tool/mfa.py', 'tool/cfevents.py',
    'tool/cfframe.py', 'tool/cfproject.py', 'tool/cfmap.py', 'tool/cfsearch.py',
    'tool/build_catalog.py', 'tool/learn.py', 'tool/res.py',
    'tool/mfxscan.py', 'tool/peres.py',
    'tool/data/learned.json',
)


def main():
    for name in FILES:
        if not (ROOT / name).is_file(): raise FileNotFoundError(name)
    package = '%s-%s' % (RELEASE_NAME, VERSION)
    target = ROOT / 'builds' / 'release' / (package + '-source.zip')
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix('.zip.tmp')
    with ZipFile(temp, 'w', ZIP_DEFLATED) as archive:
        for name in sorted(FILES):
            archive.write(ROOT / name, '%s/%s' % (package, name))
    temp.replace(target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix('.zip.sha256').write_text('%s  %s\n' % (digest, target.name), encoding='ascii')
    print(target)
    print('Files: %d; bytes: %d; SHA256: %s' % (len(FILES), target.stat().st_size, digest))


if __name__ == '__main__': main()

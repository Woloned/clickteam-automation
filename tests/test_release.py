import hashlib
import importlib.util
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('build_release', ROOT / 'scripts' / 'build_release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseTests(unittest.TestCase):
    def test_package_can_be_rebuilt_after_deleting_builds(self):
        # Assemble only required source files in a clean checkout with no builds/.
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            for name in release.FILES:
                target = checkout / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / name).read_bytes())
            for attempt in range(2):
                self.assertFalse((checkout / 'builds').exists())
                (checkout / 'tool/data/catalog.json').write_text('local catalog', encoding='utf-8')
                with patch.object(release, 'ROOT', checkout), redirect_stdout(StringIO()):
                    release.main()
                package_name = '%s-%s' % (release.RELEASE_NAME, release.VERSION)
                archive = checkout / 'builds' / 'release' / (package_name + '-source.zip')
                with ZipFile(archive) as package:
                    names = package.namelist()
                    self.assertFalse(any('/builds/' in name or name.endswith('.gitkeep') for name in names))
                    self.assertEqual(len(names), len(release.FILES))
                    self.assertIn(package_name + '/LICENSE', names)
                    self.assertNotIn(package_name + '/tool/data/catalog.json', names)
                self.assertEqual(archive.with_suffix('.zip.sha256').read_text().split()[0],
                                 hashlib.sha256(archive.read_bytes()).hexdigest())
                archive.with_suffix('.zip.sha256').unlink()
                archive.unlink()
                archive.parent.rmdir()
                (checkout / 'builds').rmdir()


if __name__ == '__main__': unittest.main()

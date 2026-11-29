import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tool'))
import cftool


class CliTests(unittest.TestCase):
    def test_default_paths_do_not_depend_on_working_directory(self):
        self.assertEqual(cftool.default_output('Game.mfa'), str(ROOT / 'builds' / 'Game-edited.mfa'))
        self.assertEqual(cftool.default_output('Game.mfa', True), str(ROOT / 'builds' / 'Game_src'))

    def test_existing_output_requires_force(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.mfa'
            target = Path(directory) / 'target.mfa'
            source.touch(); target.touch()
            with self.assertRaises(FileExistsError): cftool.validate_output(source, target)
            cftool.validate_output(source, target, True)

    def test_source_can_be_replaced_only_with_overwrite(self):
        with tempfile.NamedTemporaryFile() as source:
            with self.assertRaises(FileExistsError): cftool.validate_output(source.name, source.name)
            cftool.validate_output(source.name, source.name, True)

    def test_hardlink_requires_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.mfa'; source.touch()
            target = Path(directory) / 'alias.mfa'
            try: os.link(source, target)
            except OSError: self.skipTest('hard links unavailable')
            with self.assertRaises(FileExistsError): cftool.validate_output(source, target)
            cftool.validate_output(source, target, True)

    def test_default_output_uses_next_free_name(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(cftool, 'BUILDS', directory):
            first = Path(directory) / 'Game-edited.mfa'
            second = Path(directory) / 'Game-edited-2.mfa'
            first.write_bytes(b'first'); second.write_bytes(b'second')
            self.assertEqual(cftool.default_output('Game.mfa'), str(Path(directory) / 'Game-edited-3.mfa'))
            self.assertEqual(cftool.default_output('Game.mfa', overwrite=True), str(first))
            self.assertEqual(first.read_bytes(), b'first')
            self.assertEqual(second.read_bytes(), b'second')

    def test_cli_overwrite_and_force_allow_source_as_output(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'Game.mfa'; source.touch()
            for command in ('build', 'run'):
                args = [command, str(source), 'text' if command == 'build' else 'edit.py', str(source)]
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exit_info:
                    cftool.main(args)
                self.assertEqual(exit_info.exception.code, 1)
                for flag in ('--overwrite', '--force'):
                    if command == 'build':
                        with patch.object(cftool, 'build') as build:
                            self.assertEqual(cftool.main(args + [flag]), 0)
                            build.assert_called_once_with(str(source), 'text', str(source))
                    else:
                        from unittest.mock import mock_open
                        with patch.object(cftool.P.Project, 'load') as load, \
                                patch('builtins.open', mock_open(read_data='pass')), \
                                contextlib.redirect_stdout(io.StringIO()):
                            self.assertEqual(cftool.main(args + [flag]), 0)
                            load.return_value.save.assert_called_once_with(str(source))

    def test_export_default_and_explicit_paths(self):
        with patch.object(cftool, 'export') as export:
            self.assertEqual(cftool.main(['export', 'Game.mfa']), 0)
            export.assert_called_with('Game.mfa', str(ROOT / 'builds' / 'Game_src'))
            cftool.main(['export', 'Game.mfa', 'custom/export'])
            export.assert_called_with('Game.mfa', 'custom/export')

    def test_build_default_and_explicit_paths(self):
        with patch.object(cftool, 'validate_output'), patch.object(cftool, 'build') as build:
            cftool.main(['build', 'Game.mfa', 'text'])
            build.assert_called_with('Game.mfa', 'text', str(ROOT / 'builds' / 'Game-edited.mfa'))
            cftool.main(['build', 'Game.mfa', 'text', 'custom/output.mfa'])
            build.assert_called_with('Game.mfa', 'text', 'custom/output.mfa')

    def test_check_failure_reaches_exit_status(self):
        with patch.object(cftool, 'check', return_value=2):
            self.assertEqual(cftool.main(['check', 'Game.mfa']), 1)
        with patch.object(cftool, 'check', return_value=0):
            self.assertEqual(cftool.main(['check', 'Game.mfa']), 0)

    def test_check_detects_added_events(self):
        from types import SimpleNamespace
        frame = SimpleNamespace(f={}, events_bytes=lambda: [b'event'])
        project = SimpleNamespace(frame_names=['Test'], app={}, cat={}, frame=lambda _: frame)
        text = SimpleNamespace(export_text=lambda: '', import_text=lambda _: ([b'event', b'extra'], []))
        with patch.object(cftool.P.Project, 'load', return_value=project), \
                patch.object(cftool.F, 'FrameText', return_value=text), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cftool.check('Game.mfa'), 1)

    def test_missing_input_is_a_readable_error(self):
        result = subprocess.run([sys.executable, str(ROOT / 'tool' / 'cftool.py'), 'check',
                                 str(ROOT / 'builds' / 'does-not-exist.mfa')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('ERROR:', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_help_and_invalid_commands(self):
        for args, code in [(['--help'], 0), (['--version'], 0), (['invalid'], 2), (['build'], 2)]:
            result = subprocess.run([sys.executable, str(ROOT / 'tool' / 'cftool.py'), *args],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertNotIn('Traceback', result.stderr)


if __name__ == '__main__': unittest.main()

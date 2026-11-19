import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from host.__main__ import main
from host.config import load_config, validate


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'drive1').mkdir()
        self.path = self.root / 'snltcp_config.json'
        self.write_config()

    def write_config(self, **changes):
        config = dict(serial_port='/dev/ttyACM0', drives={'1': './drive1'})
        config.update(changes)
        self.path.write_text(json.dumps(config))

    def test_config_defaults_and_paths_relative_to_config(self):
        config = validate(load_config(self.path))
        self.assertEqual(config['drives'], {'1': str((self.root / 'drive1').resolve())})
        self.assertEqual((config['baud_rate'], config['stop_bits'], config['rtscts']),
                         (9600, 2, False))

    def test_check_config_needs_no_serial_module_and_cli_overrides(self):
        (self.root / 'other').mkdir()
        self.write_config(rtscts=True)
        output = io.StringIO()
        with patch.dict('sys.modules', {'serial': None}), contextlib.redirect_stdout(output):
            self.assertEqual(main(['--config', str(self.path), '--check-config',
                                   '--port', 'COM3', '--baud', '19200', '--stop-bits', '1.5',
                                   '--no-rtscts', '--drive', '2=' + str(self.root / 'other')]), 0)
        config = json.loads(output.getvalue())
        self.assertEqual((config['serial_port'], config['baud_rate'],
                          config['stop_bits'], config['rtscts']), ('COM3', 19200, 1.5, False))
        self.assertEqual(set(config['drives']), {'1', '2'})

    def test_default_config_opens_one_serial_port_with_validated_settings(self):
        serial = SimpleNamespace(Serial=MagicMock())
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            with patch.dict('sys.modules', {'serial': serial}), patch('host.__main__.serve') as serve:
                self.assertEqual(main([]), 0)
                self.assertEqual(serve.call_count, 1)
                # The mocked server does not own cleanup; close its empty dispatcher here.
                serve.call_args.args[1].close()
        finally:
            os.chdir(previous)
        serial.Serial.assert_called_once_with(port='/dev/ttyACM0', baudrate=9600,
                                              bytesize=8, parity='N', stopbits=2,
                                              rtscts=False, xonxoff=False, dsrdtr=False,
                                              timeout=None, write_timeout=10)

    def test_bad_config_rejected_before_serial_open(self):
        for change in [dict(baud_rate=True), dict(baud_rate=0), dict(stop_bits=True),
                       dict(stop_bits=3), dict(rtscts='false'), dict(trace='false'),
                       dict(channel_stats=1), dict(serial_port=''),
                       dict(drives=[]), dict(drives={}), dict(drives={'9': './drive1'}),
                       dict(drives={'1': './missing'}), dict(drives={'1': None})]:
            with self.subTest(change=change):
                self.write_config(**change)
                serial = SimpleNamespace(Serial=MagicMock())
                with patch.dict('sys.modules', {'serial': serial}), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(main(['--config', str(self.path)]), 1)
                serial.Serial.assert_not_called()

    def test_missing_and_invalid_json_are_reported_cleanly(self):
        for content in ('[1]', '{bad json'):
            self.path.write_text(content)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(['--config', str(self.path)]), 1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(['--config', str(self.root / 'absent.json')]), 1)

    def test_existing_snl_extra_keys_are_not_interpreted_as_new_features(self):
        self.write_config(reply_delay_ms=0, inter_byte_delay_ms=0, trace=False, channel_stats=True)
        config = validate(load_config(self.path))
        self.assertFalse(config['trace'])
        self.assertTrue(config['channel_stats'])
        self.assertNotIn('reply_delay_ms', config)

    def test_diagnostic_flags_override_json(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(['--config', str(self.path), '--check-config',
                                   '--trace', '--channel_stats']), 0)
        config = json.loads(output.getvalue())
        self.assertTrue(config['trace'])
        self.assertTrue(config['channel_stats'])

    def test_launcher_without_options_uses_config_and_prints_version(self):
        import runpy
        import sys
        launcher = Path(__file__).resolve().parents[1] / 'snltcp_serial'
        serial = SimpleNamespace(Serial=MagicMock())
        previous = Path.cwd()
        error_output = io.StringIO()
        try:
            os.chdir(self.root)
            with patch.dict('sys.modules', {'serial': serial}), patch.object(sys, 'argv', ['snltcp_serial']), \
                    patch('host.__main__.serve') as serve, contextlib.redirect_stderr(error_output):
                with self.assertRaises(SystemExit) as result:
                    runpy.run_path(str(launcher), run_name='__main__')
                self.assertEqual(result.exception.code, 0)
                serve.call_args.args[1].close()
        finally:
            os.chdir(previous)
        self.assertIn('SNLTCP daemon 0.1.11  BSD 2-clause', error_output.getvalue())
        serial.Serial.assert_called_once()

import json
import threading
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from nousflux.app import start_local_service
from nousflux import setup
from nousflux.recon_location import model_path


class AppStartupTests(unittest.TestCase):
    def test_firmware_flash_refuses_unknown_board(self):
        with patch.object(setup, 'probe_esp32', return_value={'ok': True, 'mac': '00:00:00:00:00:00'}):
            result = setup.flash_matching_firmware('/dev/fake')
        self.assertFalse(result['ok'])
        self.assertIn('No bundled', result['message'])

    def test_model_path_uses_nousflux_state_override(self):
        with patch.dict('os.environ', {'NOUSFLUX_STATE_DIR': '/tmp/nousflux-test-state'}, clear=False):
            self.assertEqual(model_path().as_posix(), '/tmp/nousflux-test-state/zone-model.json')

    def test_local_service_serves_state(self):
        url, stop = start_local_service()
        try:
            with urlopen(url + "api/state", timeout=3) as response:
                self.assertEqual(response.status, 200)
                self.assertIsInstance(json.load(response), dict)
            with urlopen(url + "setup", timeout=3) as response:
                self.assertIn(b"FIRST-RUN WIZARD", response.read())
            with urlopen(url + "api/setup/devices", timeout=3) as response:
                self.assertIn("devices", json.load(response))
        finally:
            stop.set()


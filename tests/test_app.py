import json
import threading
import unittest
from urllib.request import urlopen

from nousflux.app import start_local_service


class AppStartupTests(unittest.TestCase):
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


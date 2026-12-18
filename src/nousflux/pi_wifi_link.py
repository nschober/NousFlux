"""Read-only telemetry for the Pi's already-associated Wi-Fi link.

This polls `iw dev <interface> link`; it neither scans nor captures packets.
The resulting RSSI is an independent RF-change channel, not a location fix.
"""
from collections import deque
import math
import re
import subprocess
import time


CONNECTED = re.compile(r'^Connected to ([0-9a-f:]{17}) \(on ([^)]+)\)$', re.M)
SIGNAL = re.compile(r'^\s*signal:\s*(-?\d+) dBm$', re.M)
BITRATE = re.compile(r'^\s*(rx|tx) bitrate:\s*([0-9.]+) MBit/s$', re.M)


def parse_iw_link(text):
    """Extract only association-level radio metadata from `iw link` output."""
    connection = CONNECTED.search(text)
    signal = SIGNAL.search(text)
    if not connection or not signal:
        return None
    bitrates = {kind: float(rate) for kind, rate in BITRATE.findall(text)}
    return {'bssid': connection.group(1), 'interface': connection.group(2),
            'rssi_dbm': int(signal.group(1)), 'rx_mbps': bitrates.get('rx'),
            'tx_mbps': bitrates.get('tx')}


def robust_baseline(values):
    ordered = sorted(values)
    index = len(ordered) // 2
    center = float(ordered[index] if len(ordered) % 2 else (ordered[index - 1] + ordered[index]) / 2)
    deviations = sorted(abs(value - center) for value in values)
    return center, max(1.0, 1.4826 * deviations[len(deviations) // 2])


class PiWifiLink:
    required_samples = 30

    def __init__(self, interface='wlan0'):
        self.interface = interface
        self.history = deque(maxlen=120)
        self.last_poll = 0.0
        self.last = None
        self.baseline = None
        self.calibration_samples = deque(maxlen=80)
        self.calibration_state = 'not_calibrated'
        self.last_error = None

    def poll(self, now=None):
        now = time.monotonic() if now is None else now
        if now - self.last_poll < .8:
            return self.last
        self.last_poll = now
        try:
            process = subprocess.run(['iw', 'dev', self.interface, 'link'], text=True,
                                     capture_output=True, timeout=1, check=False)
            result = parse_iw_link(process.stdout)
        except (OSError, subprocess.TimeoutExpired) as error:
            self.last_error = str(error)
            return self.last
        if result is None:
            self.last_error = 'not associated'
            return self.last
        if self.last and self.last['bssid'] != result['bssid']:
            self.baseline = None
            self.calibration_samples.clear()
            self.calibration_state = 'not_calibrated'
        self.last_error = None
        self.last = result
        self.history.append(result['rssi_dbm'])
        if self.calibration_state == 'collecting':
            self.calibration_samples.append(result['rssi_dbm'])
            if len(self.calibration_samples) >= self.required_samples:
                self.baseline = robust_baseline(self.calibration_samples)
                self.calibration_state = 'ready'
        return result

    def start_calibration(self):
        self.baseline = None
        self.calibration_samples.clear()
        self.calibration_state = 'collecting'

    def clear_calibration(self):
        self.baseline = None
        self.calibration_samples.clear()
        self.calibration_state = 'not_calibrated'

    def score(self):
        if self.calibration_state != 'ready' or len(self.history) < 6:
            return 0
        current, current_scale = robust_baseline(list(self.history)[-6:])
        baseline, baseline_scale = self.baseline
        shift = abs(current - baseline) / max(1.0, baseline_scale)
        variation = max(0.0, current_scale - baseline_scale)
        return min(100, round(max(0.0, (shift - 2.0) * 20.0 + variation * 12.0)))

    def features(self):
        values = list(self.history)[-12:]
        if len(values) < 6:
            return {}
        center, scale = robust_baseline(values)
        return {'pi_wifi:median_dbm': center, 'pi_wifi:spread_db': scale}

    def diagnostics(self):
        if not self.last:
            return {'role': 'pi_wifi', 'port': self.interface, 'packets': 0,
                    'available': False, 'error': self.last_error or 'waiting for link'}
        return {'role': 'pi_wifi', 'port': self.interface, 'packets': len(self.history),
                'available': True, 'rssi_dbm': self.last['rssi_dbm'],
                'rx_mbps': self.last['rx_mbps'], 'tx_mbps': self.last['tx_mbps'],
                'history': list(self.history), 'variation_score': self.score(),
                'calibration_state': self.calibration_state,
                'calibration_samples': len(self.calibration_samples)}

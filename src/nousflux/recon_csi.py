"""Read receive-only CSI telemetry from USB ESP32 receivers."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
import math
import re
import time

from .recon_location import MovementLocator


MARAUDER = re.compile(
    rb'^CSI motion\s*\|\s*state=(CALIBRATING|LOW DATA|LOW_DATA|STILL|POSSIBLE|MOTION)'
    rb'\s*\|\s*motion=(\d+)\s*\|\s*reliability=(\d+)'
    rb'.*?\|\s*rate=(\d+)/s'
)
STATES = {b'CALIBRATING': 0, b'LOW DATA': 1, b'LOW_DATA': 1,
          b'STILL': 2, b'POSSIBLE': 3, b'MOTION': 4}
CSI_LAYOUT = 'lltf20-bins2-25-v1'
USB_BRIDGES = {(0x1a86, 0x7523), (0x10c4, 0xea60), (0x0403, 0x6001)}


def receiver_ports():
    """Find USB UART bridges used by the ESP32 firmware, excluding GPS devices."""
    try:
        from serial.tools.list_ports import comports
        return sorted(port.device for port in comports()
                      if (port.vid, port.pid) in USB_BRIDGES)
    except ImportError:
        return []


def decode_receiver(line):
    """Validate one frame from the Fieldstation ESP32 receiver firmware."""
    try:
        frame = json.loads(line)
        if (not isinstance(frame, dict) or frame.get('v') != 1
                or frame.get('type') != 'csi' or frame.get('layout') != CSI_LAYOUT
                or not all(isinstance(frame.get(key), str)
                           and re.fullmatch('[0-9a-f]{12}', frame[key])
                           for key in ('rx', 'ap'))
                or type(frame.get('ch')) is not int or not 1 <= frame['ch'] <= 14
                or type(frame.get('seq')) is not int or frame['seq'] < 0
                or type(frame.get('us')) is not int or frame['us'] < 0):
            return None
        amp = frame.get('amp')
        if (not isinstance(amp, list) or len(amp) != 48
                or not all(type(value) in (int, float) and math.isfinite(value)
                           and 0 <= value <= 256 for value in amp) or not any(amp)):
            return None
        return frame
    except (ValueError, TypeError, RecursionError):
        return None


def open_receiver(path):
    import serial
    stream = serial.Serial(port=None, baudrate=115200, timeout=0, exclusive=True)
    stream.dtr = stream.rts = False
    stream.port = path
    stream.open()
    stream.reset_input_buffer()
    return stream


def window_motion_score(means, quiet_variance):
    """Score short-window amplitude variation against a slowly learned floor.

    This is motion evidence on one Wi-Fi path, not a person count or range.
    A relative variation gate keeps ordinary small signal fluctuations quiet.
    """
    if len(means) < 20:
        return 0, quiet_variance
    window = list(means)[-20:]
    mean = sum(window) / len(window)
    variance = sum((value - mean) ** 2 for value in window) / len(window)
    relative = math.sqrt(variance) / max(mean, 1)
    if quiet_variance is None:
        quiet_variance = variance
    else:
        # Follow a quieter room quickly; absorb activity very slowly.
        speed = .1 if variance < quiet_variance else .002
        quiet_variance += speed * (variance - quiet_variance)
    quiet_relative = math.sqrt(max(0, quiet_variance)) / max(mean, 1)
    excess = relative - max(.04, quiet_relative * 2)
    return min(100, round(max(0, excess) * 100 / .12)), quiet_variance


def decode_radio_line(line):
    """Read the currently attached TX/RX firmware's packet diagnostics.

    These records contain packet signal levels, not CSI amplitudes or ranges.
    """
    parts = line.strip().split(b',')
    try:
        # Reciprocal-v2: TX,<AB|BA>,us,condition,sequence,rate,power,result
        #                RX,<AB|BA>,us,condition,sequence,rate,power,rssi,noise
        # These are link-health observations, not a motion score or CSI frame.
        if (len(parts) == 8 and parts[0] == b'TX' and parts[1] in (b'AB', b'BA')
                and parts[7] == b'ESP_OK'):
            stamp, condition, sequence, power = map(int, (parts[2], parts[3], parts[4], parts[6]))
            if stamp >= 0 and condition >= 0 and sequence >= 0 and 0 <= power <= 84:
                return {'role': 'reciprocal', 'direction': parts[1].decode(),
                        'kind': 'tx', 'sequence': sequence, 'condition': condition}
        if len(parts) == 9 and parts[0] == b'RX' and parts[1] in (b'AB', b'BA'):
            stamp, condition, sequence, rate, power, rssi, noise = map(int, parts[2:])
            if (stamp >= 0 and condition >= 0 and sequence >= 0 and rate >= 0 and 0 <= power <= 84
                    and -127 <= rssi <= 0 and -127 <= noise <= 0):
                return {'role': 'reciprocal', 'direction': parts[1].decode(),
                        'kind': 'rx', 'sequence': sequence, 'condition': condition,
                        'rssi_dbm': rssi, 'noise_dbm': noise}
        if len(parts) == 7 and parts[0] == b'TX' and parts[6] == b'ESP_OK':
            stamp, profile, sequence, payload = map(int, (parts[1], parts[2], parts[3], parts[5]))
            if stamp >= 0 and profile >= 0 and sequence >= 0 and 0 < payload <= 1500:
                return {'role': 'tx', 'sequence': sequence}
        if len(parts) == 8 and parts[0] == b'RX':
            stamp, profile, sequence, flag, payload, rssi, noise = map(int, parts[1:])
            if (stamp >= 0 and profile >= 0 and sequence >= 0 and flag >= 0
                    and 0 < payload <= 1500 and -127 <= rssi <= 0 and -127 <= noise <= 0):
                return {'role': 'rx', 'sequence': sequence,
                        'rssi_dbm': rssi, 'noise_dbm': noise}
    except ValueError:
        pass
    return None


def rssi_variation_score(values):
    """Summarize recent packet RSSI variation, without inferring a cause."""
    if len(values) < 10:
        return 0
    window = list(values)[-30:]
    center = sum(window) / len(window)
    spread = math.sqrt(sum((value - center) ** 2 for value in window) / len(window))
    return min(100, round(max(0, spread - 1.5) * 16))


def robust_rssi_baseline(values):
    """Return a median and a conservative scale for integer RSSI samples."""
    ordered = sorted(values)
    middle = len(ordered) // 2
    median = float(ordered[middle] if len(ordered) % 2 else
                   (ordered[middle - 1] + ordered[middle]) / 2)
    deviations = sorted(abs(value - median) for value in values)
    mad = deviations[len(deviations) // 2]
    # ESP32 RSSI is quantized in dB.  Never claim sensitivity below one step.
    return median, max(1.0, 1.4826 * mad)


class CSI:
    def __init__(self, port=None, demo=False):
        self.stream = None
        self.status = 'Searching for ESP32 CSI receivers'
        self.buffer = b''
        self.port = port
        self.streams = {}
        self.opening = {}
        self.executor = ThreadPoolExecutor(max_workers=2)
        self.closed = False
        self.buffers = {}
        self.retry_at = {}
        self.discover_at = 0
        self.links = {}
        self.locator = MovementLocator()
        self.last_frame_at = None
        self.last_serial_at = None
        self.serial_lines = 0
        self.valid_frames = 0
        self.receiver_note = ''
        self.radio_links = {}
        self.frame_times = deque(maxlen=256)
        self.targets = {}
        self.samples = deque(maxlen=700)
        self.report = None
        self.reliability = 0
        self.sample_rate = 0
        self.motion_history = deque(maxlen=30)
        self.events = []
        self.presence = None
        # Packet RSSI is not CSI.  This optional baseline enables a visible,
        # explicitly labelled *link-change* indication for the firmware that is
        # currently flashed to the two ESP32s; it does not locate a person.
        self.radio_calibration = {'state': 'not_calibrated', 'started_at': None,
                                  'samples': {}, 'baselines': {}}
        self.serial_suspended = False
        self.demo = demo
        if demo:
            self.status = 'Simulated CSI feed'
            self.report = (time.monotonic(), 55, 4, 1)
            self.reliability, self.sample_rate = 88, 49
            self.motion_history.extend([8, 12, 10, 22, 44, 54, 51, 72, 63, 55])
            self.targets = {0: (time.monotonic(), 0xA012, 56)}
            for i in range(620):
                t = i / 20
                value = 3000 * math.sin(math.tau * .3 * t) + 750 * math.sin(math.tau * 1.2 * t)
                self.samples.append((t, value))
        elif port:
            self.status = 'Opening CSI receiver'

    def close(self):
        self.closed = True
        if self.stream:
            self.stream.close()
            self.stream = None
        for stream in self.streams.values():
            stream.close()
        self.streams.clear()
        self.buffers.clear()
        for future in self.opening.values():
            if future.done():
                self.discard_after_close(future)
        self.opening.clear()
        self.executor.shutdown(wait=False, cancel_futures=True)

    def suspend_serial(self, suspended=True):
        """Release USB UARTs while setup probes or flashes a selected node."""
        self.serial_suspended = bool(suspended)
        if not suspended:
            self.discover_at = 0
            return
        for stream in self.streams.values():
            stream.close()
        self.streams.clear()
        self.buffers.clear()
        self.radio_links.clear()
        for future in self.opening.values():
            future.cancel()
        self.opening.clear()

    def discard_after_close(self, future):
        if not self.closed or future.cancelled():
            return
        try:
            stream = future.result()
        except (OSError, ImportError, ValueError):
            return
        stream.close()

    def feed_receiver(self, line, path='serial'):
        frame = decode_receiver(line)
        if frame is None:
            return False
        now = time.monotonic()
        key = (path, frame['rx'], frame['ap'], frame['ch'])
        old = self.links.get(key)
        if old and (frame['seq'] <= old['seq'] or frame['us'] <= old['us']):
            if frame['seq'] == old['seq']:
                return True
            old = None  # Firmware reboot or counter wrap; restart calibration.
        amps = frame['amp']
        if old and now - old['at'] < 2:
            change = sum(abs(a - b) for a, b in zip(amps, old['amp'])) / 48
            baseline = old['baseline']
            count = old['count'] + 1
            # Slowly follow the quiet-room variation, but not sudden movement.
            baseline += .02 * min(change - baseline, baseline + 1)
            score = min(100, round(max(0, change - baseline) * 100 / max(4, baseline * 3)))
        else:
            change, baseline, count, score = 0, 2., 1, 0
        means = deque(old['means'], maxlen=50) if old and now - old['at'] < 2 else deque(maxlen=50)
        means.append(sum(amps) / len(amps))
        window_score, quiet_variance = window_motion_score(
            means, old['quiet_variance'] if old and now - old['at'] < 2 else None)
        score = max(score, window_score)
        frames = deque(old['frames'], maxlen=64) if old else deque(maxlen=64)
        frames.append((now, amps))
        self.links[key] = {'seq': frame['seq'], 'us': frame['us'], 'at': now,
                           'amp': amps, 'baseline': max(.2, baseline), 'count': count,
                           'score': score, 'frames': frames, 'means': means,
                           'quiet_variance': quiet_variance}
        self.last_frame_at = now
        self.valid_frames += 1
        self.receiver_note = ''
        self.frame_times.append(now)
        while self.frame_times and now - self.frame_times[0] > 1:
            self.frame_times.popleft()
        fresh = [item for item in self.links.values() if now - item['at'] < 2]
        ready = [item for item in fresh if item['count'] >= 20]
        aggregate = max((item['score'] for item in ready), default=0)
        state = 3 if aggregate >= 28 else 2 if ready else 0
        self.report = (now, aggregate, state, 0)
        self.reliability = 0  # Uncalibrated amplitudes cannot establish occupancy.
        self.sample_rate = len(self.frame_times)
        self.status = f'ESP32 CSI · {len({item[0] for item in self.links if now - self.links[item]["at"] < 2})} receiver(s)'
        previous_zone = self.locator.movement_zone
        self.locator.update(self.links, aggregate, now)
        if self.locator.movement_zone and self.locator.movement_zone != previous_zone:
            self.events.append({'kind': 'calibrated_movement_zone',
                                'zone': self.locator.movement_zone,
                                'score': aggregate, 'source': 'ESP32 CSI'})
        if count >= 20:
            tag = (sum(frame['rx'].encode()) * 257 + sum(frame['ap'].encode())
                   + frame['ch']) & 0xffff
            self.targets[key] = (now, tag, score)
        if old and count >= 20 and score >= 28 and old['score'] < 28:
            self.events.append({'kind': 'csi_path_motion', 'receiver': frame['rx'],
                                'ap': frame['ap'], 'channel': frame['ch'],
                                'score': score, 'source': 'ESP32 CSI'})
        return True

    def feed_radio(self, line, path='serial'):
        packet = decode_radio_line(line)
        if packet is None:
            return False
        now = time.monotonic()
        if packet['role'] == 'reciprocal':
            item = self.radio_links.get(path)
            if item is None or item['role'] != 'reciprocal':
                item = {'role': 'reciprocal', 'count': 0, 'directions': {}}
                self.radio_links[path] = item
            direction = item['directions'].setdefault(packet['direction'],
                                                       {'tx': 0, 'rx': 0, 'rssi_history': deque(maxlen=50)})
            direction[packet['kind']] += 1
            if packet['kind'] == 'rx':
                direction['rssi_dbm'] = packet['rssi_dbm']
                direction['noise_dbm'] = packet['noise_dbm']
                direction['rssi_history'].append(packet['rssi_dbm'])
                self._radio_observation(path, packet['direction'], packet['rssi_dbm'], now)
            item['at'] = now
            item['count'] += 1
            self.receiver_note = ('Reciprocal link telemetry is live; '
                                  'no motion decision is enabled until calibrated')
            return True
        item = self.radio_links.get(path)
        if item is None or item['role'] != packet['role']:
            item = {'role': packet['role'], 'count': 0, 'rssi_history': deque(maxlen=50)}
            self.radio_links[path] = item
        item.update(packet)
        item['at'] = now
        item['count'] += 1
        if packet['role'] == 'rx':
            item['rssi_history'].append(packet['rssi_dbm'])
        self.receiver_note = 'TX/RX packet telemetry is live; this firmware does not send CSI'
        return True

    def start_radio_calibration(self):
        """Begin an empty-room RSSI baseline; caller must provide the quiet room."""
        self.radio_calibration = {'state': 'collecting', 'started_at': time.monotonic(),
                                  'samples': {}, 'baselines': {}}

    def clear_radio_calibration(self):
        self.radio_calibration = {'state': 'not_calibrated', 'started_at': None,
                                  'samples': {}, 'baselines': {}}

    def _radio_observation(self, path, direction, rssi_dbm, now):
        calibration = self.radio_calibration
        if calibration['state'] != 'collecting':
            return
        key = f'{path}:{direction}'
        values = calibration['samples'].setdefault(key, deque(maxlen=80))
        values.append(rssi_dbm)
        # A reciprocal baseline requires both over-the-air directions.  Thirty
        # samples per direction is a short, observable startup check, not a
        # universal environmental model.
        ready = {name: series for name, series in calibration['samples'].items()
                 if len(series) >= 30}
        directions = {name.rsplit(':', 1)[-1] for name in ready}
        if {'AB', 'BA'} <= directions:
            calibration['baselines'] = {
                name: robust_rssi_baseline(series) for name, series in ready.items()}
            calibration['state'] = 'ready'
            calibration['completed_at'] = now

    def radio_calibration_status(self):
        calibration = self.radio_calibration
        sample_counts = {name: len(series) for name, series in calibration['samples'].items()}
        return {'state': calibration['state'], 'required_samples_per_direction': 30,
                'sample_counts': sample_counts,
                'baseline_directions': sorted(calibration['baselines'])}

    def radio_motion_score(self):
        """Score calibrated reciprocal RSSI change, not occupancy or position."""
        calibration = self.radio_calibration
        if calibration['state'] != 'ready':
            return 0
        evidence = []
        for path, item in self.radio_links.items():
            if item.get('role') != 'reciprocal':
                continue
            for direction, values in item['directions'].items():
                key = f'{path}:{direction}'
                baseline = calibration['baselines'].get(key)
                history = values['rssi_history']
                if baseline is None or len(history) < 10:
                    continue
                center, spread = robust_rssi_baseline(list(history)[-12:])
                base_center, base_spread = baseline
                shift = abs(center - base_center) / max(1.0, base_spread)
                variation = max(0.0, spread - base_spread)
                evidence.append(max(0.0, (shift - 2.0) * 20.0 + variation * 12.0))
        return min(100, round(max(evidence, default=0.0)))

    def radio_features(self):
        """Recent reciprocal-link summaries for a labelled local classifier."""
        result = {}
        for path, item in self.radio_links.items():
            if item.get('role') != 'reciprocal':
                continue
            for direction, values in item['directions'].items():
                history = list(values['rssi_history'])[-20:]
                if len(history) < 10:
                    continue
                center, scale = robust_rssi_baseline(history)
                # Port/direction names remain stable within one deployment; a
                # saved model is never treated as portable across hardware.
                name = f'esp32:{path}:{direction}'
                result[f'{name}:median_dbm'] = center
                result[f'{name}:spread_db'] = scale
        return result

    def set_report(self, now, score, state, presence, reliability, rate, source):
        if not (0 <= score <= 100 and 0 <= state <= 4 and presence in (0, 1)
                and 0 <= reliability <= 100 and rate >= 0):
            return
        self.report = now, score, state, presence
        self.reliability, self.sample_rate = reliability, rate
        self.status = source
        if presence != self.presence and state > 1:
            self.events.append({'kind': 'csi_presence', 'active': bool(presence),
                                'score': score, 'reliability': reliability,
                                'source': source})
            self.presence = presence

    def tick_history(self):
        if self.report:
            stamp, score, state, _ = self.report
            self.motion_history.append(score if self.active(stamp) and state > 1 else None)

    def feed(self, line):
        fields = line.split(b',')
        now = time.monotonic()
        try:
            if fields[0] == b'$S' and len(fields) in (17, 18):
                score, state = int(fields[2]), int(fields[3])
                presence = int(fields[17]) if len(fields) == 18 else state == 4
                self.set_report(now, score, state, presence, int(fields[8]),
                                int(fields[4]), 'M5MonsterC5 serial feed')
            elif fields[0] == b'$T' and len(fields) == 8:
                index, tag, score = int(fields[1]), int(fields[2], 16), int(fields[5])
                if 0 <= index < 4 and 0 <= tag <= 65535 and 0 <= score <= 100:
                    previous = self.targets.get(index)
                    self.targets[index] = now, tag, score
                    active = score >= 28
                    if active and (previous is None or not self.active(previous[0])
                                   or previous[1] != tag or previous[2] < 28):
                        self.events.append({'kind': 'csi_path_motion', 'path': f'{tag:04X}',
                                            'score': score})
            elif fields[0] == b'$V' and len(fields) == 6:
                ms, value, _, count, quality = map(int, fields[1:])
                if count > 0 and quality >= 20:
                    stamp = ms / 1000
                    if self.samples and stamp <= self.samples[-1][0]:
                        self.samples.clear()
                    self.samples.append((stamp, value))
                    self.last_vital = now
            elif match := MARAUDER.match(line):
                state = STATES[match[1]]
                self.set_report(now, int(match[2]), state, state == 4, int(match[3]),
                                int(match[4]), 'ESP32 Marauder CSI')
        except ValueError:
            return

    def poll(self):
        if self.demo:
            return
        if self.serial_suspended:
            return
        now = time.monotonic()
        if now >= self.discover_at:
            paths = [self.port] if self.port else receiver_ports()
            self.discover_at = now + 3
            for path in list(self.streams):
                if path not in paths:
                    self.streams.pop(path).close()
                    self.buffers.pop(path, None)
                    self.radio_links.pop(path, None)
            for path in paths:
                if path in self.streams or path in self.opening or now < self.retry_at.get(path, 0):
                    continue
                future = self.executor.submit(open_receiver, path)
                future.add_done_callback(self.discard_after_close)
                self.opening[path] = future
        for path, future in list(self.opening.items()):
            if not future.done():
                continue
            del self.opening[path]
            try:
                stream = future.result()
                if self.closed or (not self.port and path not in receiver_ports()):
                    stream.close()
                    continue
                self.streams[path] = stream
                self.buffers[path] = b''
            except (OSError, ImportError, ValueError) as error:
                self.retry_at[path] = now + 3
                self.status = f'{path}: {error}'
        for path, stream in list(self.streams.items()):
            try:
                chunk = stream.read(8192)
            except OSError:
                stream.close()
                del self.streams[path]
                self.buffers.pop(path, None)
                self.radio_links.pop(path, None)
                self.retry_at[path] = now + 3
                self.status = f'{path}: disconnected'
                continue
            if not chunk:
                continue
            *lines, tail = (self.buffers[path] + chunk).split(b'\n')
            self.buffers[path] = tail if len(tail) <= 2048 else b''
            for line in lines:
                if len(line) > 2048:
                    continue
                line = line.strip()
                self.last_serial_at = now
                self.serial_lines += 1
                if not self.feed_receiver(line, path):
                    if self.feed_radio(line, path):
                        continue
                    self.feed(line)
                    # The ESP-IDF boot and Wi-Fi messages provide useful
                    # connection diagnostics without displaying raw serial
                    # output, which may contain local network details.
                    if b'Survey AP connected' in line:
                        self.receiver_note = 'Survey Wi-Fi connected; waiting for CSI frames'
                    elif b'Survey Wi-Fi disconnected' in line:
                        self.receiver_note = 'Survey Wi-Fi disconnected; check AP settings'
                    elif b'Set the survey SSID' in line:
                        self.receiver_note = 'Receiver needs a survey Wi-Fi SSID'
                    elif b'Gateway echo unavailable' in line:
                        self.receiver_note = 'Gateway echo unavailable; CSI traffic may be sparse'
                    elif line.startswith((b'TX,', b'RX,', b'PROFILE,', b'SUMMARY,')):
                        self.receiver_note = 'Serial firmware sends TX/RX telemetry, not CSI frames'
        if self.last_frame_at is None and self.streams:
            self.status = (f'{len(self.streams)} serial device(s) · '
                           + (self.receiver_note or 'waiting for CSI / Wi-Fi join'))
        elif self.last_frame_at is not None and now - self.last_frame_at > 4:
            self.status = (f'{len(self.streams)} serial receiver(s) · no recent CSI frames')
            self.locator.movement_zone = None
            self.locator.result = {'status': 'unknown' if self.locator.model else 'uncalibrated'}
            self.locator.distance_ranges_m = {}

    def diagnostics(self):
        """Return a compact, honest live-health snapshot for the radar UI."""
        now = time.monotonic()
        discovered = [self.port] if self.port else receiver_ports()
        frame_age = None if self.last_frame_at is None else round(now - self.last_frame_at, 1)
        return {'ports': len(discovered), 'open': len(self.streams),
                'required_for_zones': 2,
                'missing_for_zones': max(0, 2-len(discovered)),
                'frames': self.valid_frames, 'lines': self.serial_lines,
                'last_frame_age_s': frame_age, 'rate_hz': self.sample_rate,
                'note': self.receiver_note, 'status': self.status}

    def radio_diagnostics(self):
        """Expose only recent TX/RX packet metrics to the web display."""
        now = time.monotonic()
        devices = []
        for path, item in sorted(self.radio_links.items()):
            if now - item['at'] > 3:
                continue
            entry = {'port': path, 'role': item['role'], 'packets': item['count']}
            if item['role'] == 'rx':
                entry.update(rssi_dbm=item['rssi_dbm'], noise_dbm=item['noise_dbm'],
                             history=list(item['rssi_history']),
                             variation_score=rssi_variation_score(item['rssi_history']))
            elif item['role'] == 'reciprocal':
                entry['directions'] = {
                    direction: {'tx': values['tx'], 'rx': values['rx'],
                                'rssi_dbm': values.get('rssi_dbm'),
                                'noise_dbm': values.get('noise_dbm'),
                                'history': list(values['rssi_history']),
                                'variation_score': rssi_variation_score(values['rssi_history'])}
                    for direction, values in item['directions'].items()
                }
                entry['variation_score'] = max(
                    (value['variation_score'] for value in entry['directions'].values()), default=0)
            devices.append(entry)
        return devices

    def take_events(self):
        events, self.events = self.events, []
        return events

    def active(self, stamp):
        return self.demo or time.monotonic() - stamp < 4

    def rates(self):
        if not self.demo and not self.active(getattr(self, 'last_vital', -math.inf)):
            return None, None
        if len(self.samples) < 250 or self.samples[-1][0] - self.samples[0][0] < 25:
            return None, None
        if not self.demo and (not self.report or not self.active(self.report[0])
                              or self.report[2] != 2 or self.reliability < 30):
            return None, None
        try:
            import numpy as np
        except ImportError:
            return None, None
        timestamps, values = np.array(self.samples).T
        if max(np.diff(timestamps)) > .5:
            return None, None
        grid = np.arange(timestamps[0], timestamps[-1], .05)
        series = np.interp(grid, timestamps, values)
        series -= np.linspace(series[0], series[-1], len(series))
        strengths = abs(np.fft.rfft((series - series.mean()) * np.hanning(len(series))))
        bins = np.fft.rfftfreq(len(series), .05)

        def peak(mask):
            indexes = np.flatnonzero(mask)
            index = indexes[strengths[indexes].argmax()]
            power = strengths[index]
            baseline = np.median(strengths[indexes])
            separated = indexes[abs(bins[indexes] - bins[index]) > .06]
            if power <= max(1e-8, 5 * baseline):
                return None
            if separated.size and strengths[separated].max() >= .7 * power:
                return None
            return float(bins[index])

        breath = peak((bins >= .1) & (bins <= .55))
        heart = None
        if breath:
            mask = (bins >= .82) & (bins <= 2.19)
            for harmonic in range(2, int(2.19 / breath) + 2):
                mask &= abs(bins - harmonic * breath) > .045
            if mask.any():
                heart = peak(mask)
        return tuple(round(frequency * 60) if frequency else None for frequency in (breath, heart))

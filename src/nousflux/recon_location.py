"""Estimate a calibrated CSI movement zone from two receiver windows.

The model format is NousFlux's zone-model.json. A zone is a labeled area
recorded on site, not a geographic coordinate or an inferred person position.
"""
from collections import defaultdict
import json
import math
import os
from pathlib import Path
import time


LAYOUT = 'lltf20-bins2-25-v1'


def measured_ranges(model, zone):
    """Return operator-measured receiver-to-zone intervals, never CSI meters."""
    if not isinstance(model, dict) or not isinstance(zone, str):
        return {}
    metadata = model.get('zone_distances_m', {})
    if not isinstance(metadata, dict) or not isinstance(metadata.get(zone), dict):
        return {}
    links = model.get('links')
    if not isinstance(links, dict):
        return {}
    receivers = {key.split('/', 1)[0] for key in links if isinstance(key, str)}
    ranges = {}
    for receiver, bounds in metadata[zone].items():
        if receiver not in receivers or not isinstance(bounds, (tuple, list)) or len(bounds) != 2:
            continue
        near, far = bounds
        if (type(near) not in (int, float) or type(far) not in (int, float)
                or not math.isfinite(near) or not math.isfinite(far)
                or near < 0 or far < near):
            continue
        ranges[receiver] = (float(near), float(far))
    return ranges


def triangulate_two_receiver_ranges(receiver_a, receiver_b, range_a_m, range_b_m):
    """Return the two possible 2-D positions from calibrated ranges.

    ``receiver_a`` and ``receiver_b`` are ``(x, y)`` positions in metres and
    each range is a measured distance in metres.  The result is expressed in
    the same coordinate system.  Two receivers alone have a mirror ambiguity,
    so callers receive both candidates and must use a third constraint (for
    example a room boundary) before choosing one.  CSI amplitude changes are
    deliberately *not* accepted as a range measurement.

    Return ``None`` for impossible or degenerate geometry.
    """
    values = (*receiver_a, *receiver_b, range_a_m, range_b_m)
    if (len(receiver_a) != 2 or len(receiver_b) != 2
            or any(type(value) not in (int, float) or not math.isfinite(value)
                   for value in values)):
        return None
    ax, ay, bx, by, radius_a, radius_b = map(float, values)
    if radius_a < 0 or radius_b < 0:
        return None
    dx, dy = bx - ax, by - ay
    baseline = math.hypot(dx, dy)
    if baseline == 0:
        return None
    # Distance from A along the A->B baseline, followed by its perpendicular.
    along = (radius_a * radius_a - radius_b * radius_b + baseline * baseline) / (2 * baseline)
    height_squared = radius_a * radius_a - along * along
    # Permit a tiny floating-point underflow at a tangent intersection only.
    if height_squared < -1e-9:
        return None
    height = math.sqrt(max(0.0, height_squared))
    ux, uy = dx / baseline, dy / baseline
    base_x, base_y = ax + along * ux, ay + along * uy
    perpendicular_x, perpendicular_y = -uy * height, ux * height
    first = (base_x + perpendicular_x, base_y + perpendicular_y)
    second = (base_x - perpendicular_x, base_y - perpendicular_y)
    return (first,) if height == 0 else (first, second)


def _window_features(spec, values):
    """Build a scale-invariant CSI feature for one receiver window."""
    import numpy as np
    values = np.asarray(values, dtype=np.float64)
    tones = spec.get('tones') if isinstance(spec, dict) else None
    if (values.ndim != 2 or values.shape[0] < 4 or values.shape[1] != tones
            or not np.isfinite(values).all() or np.any(values < 0)):
        return None
    peaks = values.max(axis=1, keepdims=True)
    if np.any(peaks <= 0):
        return None
    shapes = np.log(np.maximum(values / peaks, .01))
    shapes -= np.median(shapes, axis=1, keepdims=True)
    center = np.median(shapes, axis=0)
    variation = np.median(np.abs(shapes - center), axis=0)
    return np.concatenate((center, variation))


def estimate_fingerprint_position(model, links):
    """Estimate a calibrated 2-D CSI fingerprint cell, never a CSI range.

    ``position_cells`` contains surveyed coordinates and per-link feature
    references. ``radius_m`` is operator-recorded cell spacing/uncertainty.
    """
    import numpy as np
    if not isinstance(model, dict) or not isinstance(links, dict):
        return {'status': 'unknown'}
    specs, cells = model.get('links'), model.get('position_cells')
    if (not isinstance(specs, dict) or set(specs) != set(links)
            or not isinstance(cells, dict) or len(cells) < 2):
        return {'status': 'unknown'}
    features, scales = {}, {}
    for key, spec in specs.items():
        feature = _window_features(spec, links[key])
        scale = np.asarray(spec.get('scale'), dtype=np.float64) if isinstance(spec, dict) else None
        if (feature is None or scale.shape != feature.shape or not np.isfinite(scale).all()
                or np.any(scale <= 0)):
            return {'status': 'unknown'}
        features[key], scales[key] = feature, scale
    ranked = []
    for name, cell in cells.items():
        if not isinstance(name, str) or not isinstance(cell, dict):
            continue
        try:
            x, y, radius = float(cell['x_m']), float(cell['y_m']), float(cell['radius_m'])
            refs = cell['references']
        except (KeyError, TypeError, ValueError):
            continue
        if (not all(math.isfinite(value) for value in (x, y, radius)) or radius <= 0
                or not isinstance(refs, dict) or set(refs) != set(specs)):
            continue
        distances = []
        for key in specs:
            reference = np.asarray(refs[key], dtype=np.float64)
            if reference.shape != features[key].shape or not np.isfinite(reference).all():
                distances = []
                break
            distances.append(float(np.sqrt(np.mean(np.square(
                (features[key] - reference) / scales[key])))))
        if distances:
            ranked.append((float(np.mean(distances)), name, x, y, radius))
    if len(ranked) < 2:
        return {'status': 'unknown'}
    ranked.sort()
    best, name, x, y, radius = ranked[0]
    runner_up = ranked[1][0]
    if not math.isfinite(best) or best > 1 or runner_up - best < max(.12, .20 * best):
        return {'status': 'unknown'}
    confidence = round(max(0., min(100., 100. * (runner_up - best) / max(runner_up, .001))))
    return {'status': 'estimated', 'cell': name, 'x_m': x, 'y_m': y,
            'uncertainty_m': radius, 'confidence': confidence}


def model_path():
    """Return the per-user NousFlux model path on every supported desktop OS."""
    override = os.getenv('NOUSFLUX_ZONE_MODEL')
    if override:
        return Path(override)
    explicit_state = os.getenv('NOUSFLUX_STATE_DIR')
    if explicit_state:
        return Path(explicit_state) / 'zone-model.json'
    if os.name == 'nt':
        state = Path(os.getenv('LOCALAPPDATA') or Path.home() / 'AppData/Local')
        return state / 'NousFlux/zone-model.json'
    if os.sys.platform == 'darwin':
        return Path.home() / 'Library/Application Support/NousFlux/zone-model.json'
    state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
    return state / 'nousflux/zone-model.json'


def estimate(model, links):
    """Match Fieldstation v1 fingerprints; reject weak or incomplete windows."""
    import numpy as np

    if model.get('version') != 1:
        raise ValueError('Unsupported zone model version')
    specs = model.get('links')
    if not isinstance(specs, dict) or not specs or set(specs) != set(links):
        return {'status': 'unknown'}
    scores = defaultdict(list)
    labels = None
    for key, spec in specs.items():
        feature = _window_features(spec, links[key])
        if feature is None:
            return {'status': 'unknown'}
        scale = np.asarray(spec['scale'], dtype=np.float64)
        zones = spec['zones']
        if (scale.shape != feature.shape or not np.isfinite(scale).all()
                or np.any(scale <= 0) or not isinstance(zones, dict)
                or 'empty' not in zones or len(zones) < 2):
            raise ValueError('Invalid zone model')
        if labels is None:
            labels = set(zones)
        elif labels != set(zones):
            raise ValueError('Inconsistent zone model labels')
        for label, reference in zones.items():
            reference_center = np.asarray(reference['center'], dtype=np.float64)
            radius = reference['radius']
            if (reference_center.shape != feature.shape or not np.isfinite(reference_center).all()
                    or not isinstance(radius, (int, float)) or not math.isfinite(radius) or radius <= 0):
                raise ValueError('Invalid zone reference')
            distance = np.sqrt(np.mean(np.square((feature-reference_center)/scale)))
            scores[label].append(float(distance/radius))
    ranked = sorted((float(np.mean(costs)), label) for label, costs in scores.items())
    best, zone = ranked[0]
    second = ranked[1][0]
    if (not math.isfinite(best) or best > 1 or max(scores[zone]) > 1.5
            or second-best < max(.15, .25*best)):
        return {'status': 'unknown'}
    return {'status': 'empty'} if zone == 'empty' else {'status': 'estimated', 'zone': zone}


class MovementLocator:
    def __init__(self, path=None):
        self.path = Path(path) if path else model_path()
        self.model = None
        self.model_stamp = None
        self.next_load = 0
        self.next_estimate = 0
        self.result = {'status': 'uncalibrated'}
        self.position_estimate = {'status': 'unknown'}
        self.movement_zone = None
        self.movement_at = None
        self.distance_ranges_m = {}

    def reload(self, now):
        if now < self.next_load:
            return
        self.next_load = now + 5
        try:
            stamp = self.path.stat().st_mtime_ns
            if stamp != self.model_stamp:
                model = json.loads(self.path.read_text())
                if model.get('version') != 1 or not isinstance(model.get('links'), dict):
                    raise ValueError('Unsupported zone model')
                self.model, self.model_stamp = model, stamp
        except (OSError, ValueError, TypeError, AttributeError):
            self.model = None
            self.model_stamp = None
            self.result = {'status': 'uncalibrated'}
            self.position_estimate = {'status': 'unknown'}
            self.movement_zone = None
            self.distance_ranges_m = {}

    def update(self, links, score, now=None):
        now = time.monotonic() if now is None else now
        self.reload(now)
        if self.model is None:
            return self.result
        if now < self.next_estimate:
            return self.result
        self.next_estimate = now + 1
        windows = {}
        spans = []
        for (path, rx, ap, channel), item in links.items():
            frames = [(stamp, amp) for stamp, amp in item.get('frames', ())
                      if now-stamp <= 1.5]
            if len(frames) < 4 or now-frames[-1][0] > .5:
                continue
            key = f'{rx}/{ap}/{channel}/{LAYOUT}'
            if key in windows:
                self.result = {'status': 'unknown'}
                self.position_estimate = {'status': 'unknown'}
                self.movement_zone = None
                self.distance_ranges_m = {}
                return self.result
            windows[key] = [amp for _, amp in frames]
            spans.append((frames[0][0], frames[-1][0]))
        if (not spans or min(end for _, end in spans)-max(start for start, _ in spans) < .25):
            self.result = {'status': 'unknown'}
            self.position_estimate = {'status': 'unknown'}
            self.movement_zone = None
            self.distance_ranges_m = {}
            return self.result
        try:
            self.result = estimate(self.model, windows)
            self.position_estimate = estimate_fingerprint_position(self.model, windows)
        except (ImportError, KeyError, ValueError, TypeError, OverflowError):
            self.result = {'status': 'unknown'}
            self.position_estimate = {'status': 'unknown'}
        if self.result['status'] != 'estimated':
            self.movement_zone = None
        elif score >= 28:
            self.movement_zone = self.result['zone']
            self.movement_at = now
        elif self.movement_at is None or now-self.movement_at > 3:
            self.movement_zone = None
        self.distance_ranges_m = (measured_ranges(self.model, self.movement_zone)
                                  if self.movement_zone else {})
        return self.result

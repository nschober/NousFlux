"""Small, local, labelled classifier for RF-change zones.

Zones are deployment labels, not physical coordinates.  The model deliberately
returns ``unknown`` unless each label has enough examples and one label is
meaningfully nearer than the next.  It is intended to distinguish observed
patterns such as "this room" and "upstairs", not to claim universal transfer
between buildings.
"""
import json
import math
from pathlib import Path


class RFZoneModel:
    min_samples = 20

    def __init__(self, path):
        self.path = Path(path)
        self.samples = {}
        self.load()

    def load(self):
        try:
            value = json.loads(self.path.read_text())
            if value.get('version') == 1 and isinstance(value.get('samples'), dict):
                self.samples = {label: entries for label, entries in value['samples'].items()
                                if isinstance(label, str) and isinstance(entries, list)}
        except (OSError, ValueError, TypeError):
            self.samples = {}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'version': 1, 'samples': self.samples}, separators=(',', ':')))
        temporary.replace(self.path)

    def add(self, label, features):
        if label not in ('empty', 'local_room', 'upstairs'):
            raise ValueError('unsupported zone label')
        self.samples.setdefault(label, []).append(features)

    def status(self):
        return {label: len(values) for label, values in sorted(self.samples.items())}

    def classify(self, features):
        ready = {label: values for label, values in self.samples.items()
                 if len(values) >= self.min_samples}
        if len(ready) < 2:
            return {'zone': 'unknown', 'reason': 'needs at least two labelled zones',
                    'confidence': 0, 'samples': self.status()}
        keys = sorted(set(features).intersection(*(set(row) for rows in ready.values() for row in rows)))
        if not keys:
            return {'zone': 'unknown', 'reason': 'no common live features',
                    'confidence': 0, 'samples': self.status()}
        distances = {}
        for label, rows in ready.items():
            distance = 0.0
            for key in keys:
                values = [row[key] for row in rows]
                mean = sum(values) / len(values)
                variance = sum((value - mean) ** 2 for value in values) / len(values)
                # RSSI-type feature values are quantized; never infer a scale
                # smaller than one unit merely because a short trial was flat.
                scale = max(1.0, math.sqrt(variance))
                distance += ((features[key] - mean) / scale) ** 2
            distances[label] = math.sqrt(distance / len(keys))
        ordered = sorted(distances.items(), key=lambda item: item[1])
        winner, best = ordered[0]
        runner_up = ordered[1][1]
        # A narrow winner/runner-up gap is explicitly ambiguous.
        if best > 3.0 or runner_up < best * 1.25:
            return {'zone': 'unknown', 'reason': 'zone signatures overlap',
                    'confidence': 0, 'samples': self.status(), 'distances': distances}
        confidence = min(100, round(100 * (runner_up - best) / max(runner_up, 1e-6)))
        return {'zone': winner, 'reason': 'labelled RF signature match',
                'confidence': confidence, 'samples': self.status(), 'distances': distances}

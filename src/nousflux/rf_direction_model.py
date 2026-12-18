"""Local confidence-gated learner for manually labelled RF movement events."""
import json
import math
from pathlib import Path


class RFDirectionModel:
    min_per_class = 3

    def __init__(self, path):
        self.path = Path(path)
        self.samples = []
        self.reload()

    def reload(self):
        try:
            rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        except (OSError, ValueError):
            rows = []
        self.samples = [row for row in rows if isinstance(row, dict)
                        and row.get('direction') in {'N','NE','E','SE','S','SW','W','NW'}
                        and row.get('layer') in {'above_device','device_level','below_device'}
                        and isinstance(row.get('features'), dict)
                        and all(isinstance(value, (int, float)) for value in row['features'].values())]

    def counts(self):
        result = {}
        for row in self.samples:
            key = row['layer'] + ':' + row['direction']
            result[key] = result.get(key, 0) + 1
        return result

    def predict(self, features):
        counts = self.counts()
        usable = [row for row in self.samples
                  if counts[row['layer'] + ':' + row['direction']] >= self.min_per_class]
        keys = sorted(set(features).intersection(*(set(row['features']) for row in usable))) if usable else []
        if len(keys) < 3:
            return {'status': 'insufficient', 'reason': 'need 3 manual labels for a direction/plane class',
                    'counts': counts}
        scales = {}
        for key in keys:
            values = sorted(row['features'][key] for row in usable)
            middle = values[len(values)//2]
            mad = sorted(abs(value-middle) for value in values)[len(values)//2]
            scales[key] = max(1.0, 1.4826*mad)
        neighbors = []
        for row in usable:
            distance = math.sqrt(sum(((features[key]-row['features'][key])/scales[key])**2 for key in keys)/len(keys))
            neighbors.append((distance, row))
        neighbors.sort(key=lambda item:item[0])
        closest = neighbors[:min(5, len(neighbors))]
        votes = {}
        for distance,row in closest:
            label = row['layer']+':'+row['direction']
            votes[label] = votes.get(label,0)+1/(1+distance)
        ordered = sorted(votes.items(), key=lambda item:item[1], reverse=True)
        winner, vote = ordered[0]
        runner = ordered[1][1] if len(ordered)>1 else 0
        confidence = round(100*vote/sum(votes.values()))
        if confidence < 30 or (runner and vote/runner < 1.2) or closest[0][0] > 3:
            return {'status':'ambiguous','reason':'nearest manual labels disagree','counts':counts}
        layer,direction = winner.split(':',1)
        return {'status':'automatic','layer':layer,'direction':direction,'confidence':confidence,
                'reason':'local manual-label kNN','counts':counts}

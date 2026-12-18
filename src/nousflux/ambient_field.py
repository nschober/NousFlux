"""Ambient RF Change Field (ARCF).

ARCF maps *calibrated RF propagation-change evidence*, not people, onto a
user-supplied floor-plan coordinate system.  It intentionally refuses to emit
coordinates when the measurement geometry is insufficient.  This prevents a
two-endpoint RSSI link from being displayed as a fabricated room position.
"""
from __future__ import annotations

import math


def _distance(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _independent_links(links):
    """True when at least two link axes are non-collinear in the map plane."""
    axes = []
    for link in links:
        tx, rx = link['transmitter_m'], link['receiver_m']
        dx, dy = rx[0] - tx[0], rx[1] - tx[1]
        length = math.hypot(dx, dy)
        if length:
            axes.append((dx / length, dy / length))
    return any(abs(ax * by - ay * bx) >= 0.25
               for index, (ax, ay) in enumerate(axes)
               for bx, by in axes[index + 1:])


def ambient_change_field(links, bounds_m=None, cells_per_axis=24, decay_m=1.5):
    """Return an explicitly qualified RF-change field.

    Each link must contain a known transmitter and receiver coordinate in
    metres plus a non-negative calibrated `evidence` and a [0,1] `quality`.
    The link model is a broad bistatic ellipse sensitivity prior.  Indoor
    multipath means this is a candidate region only; controlled-walk data is
    required before it can be treated as a usable location estimator.
    """
    required = {'id', 'transmitter_m', 'receiver_m', 'evidence', 'quality'}
    valid = [link for link in links if required <= set(link)
             and link['quality'] > 0 and link['evidence'] > 0]
    if bounds_m is None:
        return {'mode': 'unavailable', 'reason': 'no user-supplied map bounds',
                'effective_links': len(valid), 'blips': []}
    if len(valid) < 3:
        return {'mode': 'unavailable', 'reason': 'fewer than three independent calibrated links',
                'effective_links': len(valid), 'blips': []}
    if not _independent_links(valid):
        return {'mode': 'unavailable', 'reason': 'link geometry is collinear',
                'effective_links': len(valid), 'blips': []}
    width, height = bounds_m
    if width <= 0 or height <= 0 or cells_per_axis < 2 or decay_m <= 0:
        raise ValueError('invalid map bounds or field parameters')
    cells = []
    for iy in range(cells_per_axis):
        for ix in range(cells_per_axis):
            point = (width * (ix + .5) / cells_per_axis,
                     height * (iy + .5) / cells_per_axis)
            score = 0.0
            for link in valid:
                tx, rx = link['transmitter_m'], link['receiver_m']
                excess = max(0.0, _distance(tx, point) + _distance(point, rx) - _distance(tx, rx))
                weight = math.exp(-excess / decay_m)
                score += link['quality'] * link['evidence'] * weight
            cells.append((score, point))
    peak, point = max(cells)
    if peak <= 0:
        return {'mode': 'unavailable', 'reason': 'no positive RF-change evidence',
                'effective_links': len(valid), 'blips': []}
    return {'mode': 'candidate_region', 'reason': 'bistatic sensitivity back-projection; not target ranging',
            'effective_links': len(valid), 'blips': [{'x_m': round(point[0], 2),
            'y_m': round(point[1], 2), 'score': round(peak, 2),
            'radius_m': round(max(width, height) / cells_per_axis * 1.5, 2),
            'confidence': 'possible'}]}

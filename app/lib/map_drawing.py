"""Validate the independent, private Excalidraw drawing (never graph cards)."""

from __future__ import annotations

import copy
import json
import math
from typing import Any

from flask import abort

from app.lib.drawing_files import picture_entry

EMPTY_DRAWING: dict[str, Any] = {'elements': [], 'files': {}}
MAX_DRAWING_BYTES = 12 * 1024 * 1024
DRAWING_TYPES = {'rectangle', 'ellipse', 'diamond', 'text', 'line', 'arrow', 'freedraw', 'image'}


def validate_node_geometry(value: dict[str, Any] | None, category: str) -> dict[str, Any] | None:
    if value is None:
        return None
    allowed = {'terrain': {'line', 'rectangle'}, 'water': {'line', 'ellipse', 'freedraw'}}
    if not isinstance(value, dict) or value.get('type') not in allowed.get(category, set()):
        abort(400, 'Invalid geography shape.')
    # Reuse drawing limits, retaining geometry only: never links or card metadata.
    fields = ('type', 'x', 'y', 'width', 'height', 'angle', 'points', 'strokeWidth')
    shape = {key: value[key] for key in fields if key in value}
    shape['id'] = 'geometry'
    clean = validate_drawing({'elements': [shape], 'files': {}})['elements'][0]
    width = clean.get('strokeWidth', 2)
    if (
        isinstance(width, bool)
        or not isinstance(width, (int, float))
        or not math.isfinite(width)
        or not 0 < width <= 100
    ):
        abort(400, 'Invalid brush width.')
    if clean['type'] in ('line', 'freedraw') and len(clean['points']) < 2:
        abort(400, 'Draw at least two points.')
    return {key: clean[key] for key in fields if key in clean}


def validate_drawing(
    value: dict[str, Any] | None, *, allow_frames: bool = False, stored_files: dict[str, dict[str, Any]] | None = None
) -> dict[str, Any]:
    """The drawing as it is saved, checked, with its pictures kept apart (drawing_files.py). stored_files: the ones it had."""
    if value is None:
        return copy.deepcopy(EMPTY_DRAWING)
    if not isinstance(value, dict):
        abort(400, 'Invalid drawing.')
    try:
        size = len(json.dumps(value, allow_nan=False).encode())
        if size > MAX_DRAWING_BYTES:
            abort(400, 'Drawing exceeds 12 MB.')
    except (ValueError, TypeError, RecursionError):
        abort(400, 'Invalid drawing.')
    elements, files = value.get('elements'), value.get('files')
    if not isinstance(elements, list) or len(elements) > 2000 or not isinstance(files, dict):
        abort(400, 'A drawing supports up to 2000 elements.')
    result, ids, used_files = [], set(), set()
    for original in elements:
        if not isinstance(original, dict) or original.get('type') not in (
            DRAWING_TYPES | ({'frame'} if allow_frames else set())
        ):
            abort(400, 'Unsupported drawing element.')
        element = copy.deepcopy(original)
        key = element.get('id')
        if not isinstance(key, str) or not key or len(key) > 200 or key.startswith('kw-') or key in ids:
            abort(400, 'Invalid drawing element ID.')
        ids.add(key)
        for field in ('x', 'y', 'width', 'height', 'angle'):
            number = element.get(field, 0)
            if (
                isinstance(number, bool)
                or not isinstance(number, (int, float))
                or not math.isfinite(number)
                or abs(number) > 1000000
            ):
                abort(400, 'Invalid drawing coordinates.')
        if element.get('width', 0) < 0 or element.get('height', 0) < 0:
            abort(400, 'Invalid drawing dimensions.')
        if element['type'] == 'text':
            for field in ('text', 'originalText'):
                text = element.get(field, '')
                if not isinstance(text, str) or len(text) > 50000:
                    abort(400, 'Invalid drawing text.')
        if element['type'] in ('line', 'arrow', 'freedraw'):
            points = element.get('points')
            if not isinstance(points, list) or len(points) > 50000:
                abort(400, 'Invalid drawing points.')
            for point in points:
                # Legacy library freehand points may include a pressure value.
                # Validate it before retaining only the scene's x/y coordinates.
                if element['type'] == 'freedraw' and isinstance(point, list) and len(point) == 3:
                    pressure = point[2]
                    if (
                        isinstance(pressure, bool)
                        or not isinstance(pressure, (int, float))
                        or not math.isfinite(pressure)
                        or not 0 <= pressure <= 1
                    ):
                        abort(400, 'Invalid drawing points.')
                    point.pop()
                if (
                    not isinstance(point, list)
                    or len(point) != 2
                    or any(
                        isinstance(n, bool)
                        or not isinstance(n, (int, float))
                        or not math.isfinite(n)
                        or abs(n) > 1000000
                        for n in point
                    )
                ):
                    abort(400, 'Invalid drawing points.')
        # Drawings carry no card metadata, external embeds or executable links.
        element.pop('customData', None)
        element['link'] = None
        if not allow_frames:
            element['frameId'] = None
        if element.get('isDeleted'):
            continue
        if element['type'] == 'image':
            file_id = element.get('fileId')
            if not isinstance(file_id, str) or file_id not in files:
                abort(400, 'Missing drawing image.')
            used_files.add(file_id)
        result.append(element)
    retained_ids = {element['id'] for element in result}
    frame_ids = {element['id'] for element in result if element['type'] == 'frame'}
    for element in result:
        if allow_frames and element.get('frameId') not in frame_ids:
            element['frameId'] = None
        for field in ('startBinding', 'endBinding'):
            binding = element.get(field)
            if binding is not None and (not isinstance(binding, dict) or binding.get('elementId') not in retained_ids):
                element[field] = None
        bindings = element.get('boundElements')
        if bindings is not None:
            if not isinstance(bindings, list):
                abort(400, 'Invalid drawing bindings.')
            element['boundElements'] = [
                binding for binding in bindings if isinstance(binding, dict) and binding.get('id') in retained_ids
            ]
        if element.get('containerId') not in retained_ids:
            element['containerId'] = None
    clean_files = {}
    for file_id in used_files:
        entry = clean_files[file_id] = picture_entry(file_id, files[file_id], (stored_files or {}).get(file_id))
        if files[file_id]['dataURL'] == entry['dataURL']:
            size += entry.get('size', 0) * 4 // 3  # It counts as much as written in, as in an exported map's file.
    if size > MAX_DRAWING_BYTES:
        abort(400, 'Drawing exceeds 12 MB.')
    return {'elements': result, 'files': clean_files}

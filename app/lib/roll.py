from __future__ import annotations

import random
from collections.abc import Sequence
from typing import Any, TypeVar

T = TypeVar('T')


def roll_dice(face: int) -> int:
    number = random.randint(1, face)
    return number


def roll_multi_dice(face: int, count: int) -> tuple[list[int], int]:
    results = []
    total = 0
    for _ in range(count):
        number = random.randint(1, face)
        results.append(number)
        total += number
    return results, total


def roll_list(list: Sequence[T]) -> T:
    num = roll_dice(len(list))
    return list[num - 1]


def roll_dict(dict: dict[str, dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    keys = []
    for x in dict:
        keys.append(x)
    k = keys[random.randint(0, len(keys) - 1)]
    return k, dict[k]

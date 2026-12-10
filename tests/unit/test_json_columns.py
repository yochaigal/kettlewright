"""Typed views of the JSON kept in text columns (app/models/types.py)."""

import json

from app.models import Character, Companion, Party
from app.models.types import json_dict, json_list


def test_json_list_reads_only_lists_of_objects():
    assert json_list('[{"id": 1}, 2, "x"]') == [{'id': 1}]
    assert json_list(None) == json_list('') == json_list('not json') == json_list('{"id": 1}') == []


def test_json_dict_reads_only_objects():
    assert json_dict('{"class": "fighter"}') == {'class': 'fighter'}
    assert json_dict(None) == json_dict('[1]') == json_dict('{') == {}


def test_models_read_and_write_their_items_and_containers():
    for model in (Character, Companion, Party):
        row = model()
        row.items, row.containers = None, '[{"id": 0, "name": "Main", "slots": 10}]'
        assert row.item_list == []
        assert row.container_list == [{'id': 0, 'name': 'Main', 'slots': 10}]
        row.item_list = [{'id': 1, 'name': 'Rope', 'tags': [], 'location': 0}]
        assert json.loads(row.items) == [{'id': 1, 'name': 'Rope', 'tags': [], 'location': 0}]


def test_a_read_is_a_copy_until_assigned():
    character = Character(items='[{"id": 1, "name": "Rope", "location": 0}]')
    items = character.item_list
    items[0]['name'] = 'Torch'
    assert character.item_list[0]['name'] == 'Rope'
    character.item_list = items
    assert character.item_list[0]['name'] == 'Torch'

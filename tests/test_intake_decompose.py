import json, pytest
from overseer.intake import _parse_json


def test_parse_json_embedded_in_prose():
    result = _parse_json('Here is the result: {"a": 1} done')
    assert result == {"a": 1}


def test_parse_json_array_embedded_in_prose():
    result = _parse_json('Sure! Here you go: [1, 2, 3] that is the list.')
    assert result == [1, 2, 3]

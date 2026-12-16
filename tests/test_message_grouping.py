from types import SimpleNamespace

from linuxgram.utils.messages import group_consecutive_album_messages


def test_groups_adjacent_messages_with_same_grouped_id():
    first = SimpleNamespace(id=1, grouped_id=100)
    second = SimpleNamespace(id=2, grouped_id=100)
    third = SimpleNamespace(id=3, grouped_id=100)

    assert group_consecutive_album_messages([first, second, third]) == [[first, second, third]]


def test_keeps_regular_messages_as_individual_rows():
    first = SimpleNamespace(id=1, grouped_id=None)
    second = SimpleNamespace(id=2, grouped_id=200)
    third = SimpleNamespace(id=3, grouped_id=None)

    assert group_consecutive_album_messages([first, second, third]) == [[first], [second], [third]]


def test_does_not_merge_non_adjacent_albums():
    first = SimpleNamespace(id=1, grouped_id=300)
    separator = SimpleNamespace(id=2, grouped_id=None)
    second = SimpleNamespace(id=3, grouped_id=300)

    assert group_consecutive_album_messages([first, separator, second]) == [[first], [separator], [second]]

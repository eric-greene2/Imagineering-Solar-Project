import pytest

from solar_app.core.units import format_duration, parse_duration_minutes


@pytest.mark.parametrize("text,expected", [
    ("45", 45), ("45m", 45), ("45 min", 45), ("90 minutes", 90), ("1h", 60), ("1 h", 60), ("1h30", 90),
    ("1h 30m", 90), ("1:30", 90), ("0:45", 45), ("1.5h", 90), ("2 hours", 120), ("0", 0), ("none", 0),
    ("No limit", 0), ("off", 0), (" 15 ", 15), ("1,5h", 90),
])
def test_parse_valid(text, expected):
    assert parse_duration_minutes(text) == pytest.approx(expected)


@pytest.mark.parametrize("text", ["", "   ", "banana", "-5", "1h30x", "h", "1::30", "5 apples"])
def test_parse_invalid(text):
    assert parse_duration_minutes(text) is None


@pytest.mark.parametrize("seconds,expected", [
    (0, "0 s"), (45, "45 s"), (89, "89 s"), (90, "2 min"), (600, "10 min"), (3600, "1 h"),
    (5400, "1 h 30 min"), (7260, "2 h 1 min"),
])
def test_format_duration(seconds, expected):
    assert format_duration(seconds) == expected

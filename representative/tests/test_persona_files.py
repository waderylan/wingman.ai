from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from representative.tools.persona_files import PersonaFiles

PERSONAS = Path(__file__).resolve().parents[2] / "data" / "personas"
LA = ZoneInfo("America/Los_Angeles")


def test_event_in_another_timezone_is_compared_at_its_real_instant():
    bob = PersonaFiles(PERSONAS / "bob")  # brunch 11:00-13:00 Denver = 10:00-12:00 Los Angeles
    assert [e["summary"] for e in bob.events_between(datetime(2030, 1, 13, 9, tzinfo=LA),
                                                       datetime(2030, 1, 13, 10, 30, tzinfo=LA))] \
        == ["Family brunch for Grandma's birthday"]
    assert bob.events_between(datetime(2030, 1, 13, 12, tzinfo=LA), datetime(2030, 1, 13, 18, tzinfo=LA)) == []


def test_shift_moves_recurring_and_single_events_by_whole_weeks_keeping_local_time():
    alice = PersonaFiles(PERSONAS / "alice", shift_weeks=-2)
    saturday = alice.events_between(datetime(2029, 12, 29, 0, tzinfo=LA), datetime(2029, 12, 30, 0, tzinfo=LA))
    assert [(e["summary"], e["start"]) for e in saturday] == [
        ("Community garden shift (shift lead)", "2029-12-29T09:00:00-08:00")]
    monday = alice.events_between(datetime(2029, 12, 24, 0, tzinfo=LA), datetime(2029, 12, 25, 0, tzinfo=LA))
    assert [e["summary"] for e in monday] == ["Work"]


def test_explicit_tentative_events_read_as_tentative():
    alice = PersonaFiles(PERSONAS / "alice")
    [call] = alice.events_between(datetime(2030, 1, 13, 9, tzinfo=LA), datetime(2030, 1, 13, 12, tzinfo=LA))
    assert call["summary"].startswith("Call with sister") and call["tentative"] is True


def test_show_as_free_does_not_make_an_event_tentative():
    import icalendar
    from representative.tools.calendar import is_tentative

    event = icalendar.Event()
    event.add("transp", "TRANSPARENT")
    assert is_tentative(event) is False
    event.add("status", "TENTATIVE")
    assert is_tentative(event) is True

"""Tests for the pure who's-home logic and the notification text."""

import importlib.util
import pathlib
import sys
import unittest

_BASE = pathlib.Path(__file__).parents[1] / "custom_components/doorbell_visits"


def _load(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, _BASE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


p = _load("presence")
n = _load("message")
a = _load("analysis")

ALEX = "person.alex"
T = 100_000.0
MIN = 60.0


def house(complete=False, state=None):
    h = p.Presence([ALEX], coverage_complete=complete, state=state)
    h.phone(ALEX, True, 0)
    return h


def visit(h, entering, who=ALEX, t=T, sensor=True, now=None):
    h.visit("Front", sensor, [(who, entering, False)], t, t + 10, now or t + 20)


class Crossing(unittest.TestCase):
    def test_in_with_door_is_home_high(self):
        h = house()
        h.phone(ALEX, False, 10)
        h.door_opened("Front", T + 5)
        visit(h, True)
        s = h.status(ALEX, T + 30)
        self.assertEqual((s["state"], s["confidence"], s["source"]), ("home", "high", "door"))

    def test_door_opening_after_the_visit_still_counts(self):
        h = house()
        h.phone(ALEX, False, 10)
        visit(h, True)
        self.assertEqual(h.status(ALEX, T + 30)["state"], "away")
        h.door_opened("Front", T + 60)
        self.assertEqual(h.status(ALEX, T + 61)["state"], "home")

    def test_door_opening_too_late_is_ignored(self):
        h = house()
        h.phone(ALEX, False, 10)
        visit(h, True)
        h.door_opened("Front", T + 100)
        self.assertEqual(h.status(ALEX, T + 101)["state"], "away")

    def test_no_door_opening_changes_nothing(self):
        h = house()
        visit(h, False)
        self.assertEqual(h.status(ALEX, T + 30)["state"], "home")
        self.assertIsNone(h.status(ALEX, T + 30)["last_crossing"])

    def test_out_partial_coverage_phone_home(self):
        h = house()
        h.door_opened("Front", T - 3)
        visit(h, False)
        s = h.status(ALEX, T + MIN)
        self.assertEqual((s["state"], s["confidence"], s["conflict"]), ("away", "medium", False))
        s = h.status(ALEX, T + 45 * MIN)
        self.assertEqual((s["state"], s["conflict"]), ("away", True))

    def test_exit_confirmed_by_phone_is_high(self):
        h = house()
        h.door_opened("Front", T - 3)
        visit(h, False)
        h.phone(ALEX, False, T + 5 * MIN)
        self.assertEqual(h.status(ALEX, T + 20 * MIN)["confidence"], "high")

    def test_dead_sensor_named_is_medium_and_unknown_not_counted(self):
        h = house()
        visit(h, False, sensor=False)
        s = h.status(ALEX, T + MIN)
        self.assertEqual((s["state"], s["confidence"]), ("away", "medium"))
        visit(h, True, who=None, sensor=False, t=T + 100)
        self.assertEqual(h.unknown_inside, 0)


class RoundTrip(unittest.TestCase):
    def test_member_follows_the_last_leg(self):
        h = house()
        h.phone(ALEX, False, 10)
        h.door_opened("Front", T + 8)
        h.visit("Front", True, [(ALEX, True, True)], T, T + 20, T + 30)
        self.assertEqual(h.status(ALEX, T + 31)["state"], "home")

    def test_unknown_round_trip_is_not_counted(self):
        h = house()
        h.door_opened("Front", T + 8)
        h.visit("Front", True, [(None, True, True), (None, False, True)], T, T + 20, T + 30)
        self.assertEqual(h.unknown_inside, 0)


class Phones(unittest.TestCase):
    def test_camera_wins_ten_minutes_then_newest(self):
        h = house()
        visit(h, False, sensor=False)
        h.phone(ALEX, False, T + MIN)
        h.phone(ALEX, True, T + 2 * MIN)
        self.assertEqual(h.status(ALEX, T + 5 * MIN)["state"], "away")
        s = h.status(ALEX, T + 11 * MIN)
        self.assertEqual((s["state"], s["source"]), ("home", "phone"))

    def test_unknown_phone_is_no_evidence(self):
        h = p.Presence([ALEX], coverage_complete=False)
        h.phone(ALEX, None, 5)
        self.assertEqual(h.status(ALEX, 10)["state"], "unknown")

    def test_service_door_drops_confidence_and_phone_takes_over(self):
        h = house()
        h.door_opened("Front", T - 3)
        visit(h, False)
        h.uncovered_used("Service", T + 20 * MIN)
        s = h.status(ALEX, T + 21 * MIN)
        self.assertEqual((s["state"], s["source"]), ("home", "phone"))
        no_phone = p.Presence([ALEX], coverage_complete=False)
        visit(no_phone, True, sensor=False)
        no_phone.uncovered_used("Service", T + 20 * MIN)
        self.assertEqual(no_phone.status(ALEX, T + 21 * MIN)["confidence"], "low")

    def test_manual_then_phone_change(self):
        h = house()
        h.manual(ALEX, False, T)
        s = h.status(ALEX, T + MIN)
        self.assertEqual((s["state"], s["source"]), ("away", "manual"))
        h.phone(ALEX, False, T + 2 * MIN)
        h.phone(ALEX, True, T + 3 * MIN)
        self.assertEqual(h.status(ALEX, T + 4 * MIN)["source"], "phone")


class Household(unittest.TestCase):
    def test_unknown_estimate(self):
        h = house()
        for i, entering in enumerate((True, True, False)):
            h.door_opened("Front", T + i * 200)
            visit(h, entering, who=None, t=T + i * 200)
        self.assertEqual(h.unknown_inside, 1)
        h.reset_unknown()
        self.assertEqual(h.unknown_inside, 0)

    def test_house_empty_and_people_home(self):
        h = house()
        self.assertEqual(h.people_home(T), [ALEX])
        self.assertFalse(h.house_empty(T))
        h.phone(ALEX, False, T)
        self.assertTrue(h.house_empty(T + 1))

    def test_changes_reported_once(self):
        h = house()
        h.refresh(1)
        h.phone(ALEX, False, T)
        changes = h.refresh(T + 1)
        self.assertEqual([(c["from"], c["to"]) for c in changes], [("home", "away")])
        self.assertEqual(h.refresh(T + 2), [])

    def test_survives_restart(self):
        h = house()
        visit(h, False, sensor=False)
        again = p.Presence([ALEX], coverage_complete=False, state=h.to_dict())
        again.phone(ALEX, True, T + 100 * MIN)  # same reading as before the restart
        self.assertEqual(again.status(ALEX, T + 101 * MIN)["state"], "away")


class Zones(unittest.TestCase):
    def test_zone_direction_and_mirrored_dx(self):
        def event(zones, x=(0.9, 0.2)):
            return a.parse_event({
                "id": "z", "start_time": 0, "end_time": 5, "zones": zones,
                "data": {"path_data": [[[x[0], 0.9], 0], [[x[1], 0.9], 4]]},
            })

        self.assertEqual(a.direction([event(["outside", "inside"])], "zones"), "arriving")
        self.assertEqual(a.direction([event(["inside", "outside"])], "zones"), "leaving")
        self.assertEqual(a.direction([event(["outside"])], "zones"), "passing")
        self.assertEqual(a.direction([event([])], "dx", "dx_negative"), "arriving")


def v(people, names=None, night=False):
    directions = {d for _, d in people}
    return {
        "direction": directions.pop() if len(directions) == 1 else "mixed",
        "names": [name for name, _ in people if name],
        "people": [{"name": name, "direction": d} for name, d in people],
        "night": night,
    }


class Message(unittest.TestCase):
    def test_named(self):
        m = n.compose(v([("Sam", "arriving")]), who="teen", detail="carrying bags")
        self.assertEqual((m["title"], m["body"]), ("🏠 Sam arriving", "carrying bags"))

    def test_unnamed_uses_ai_words(self):
        m = n.compose(v([(None, "at_door")]), who="delivery guy", detail="none")
        self.assertEqual((m["title"], m["body"]), ("🔔 Delivery guy at the door", "not recognized"))
        self.assertEqual(n.compose(v([(None, "passing")]), who="nobody")["title"],
                         "👀 Someone by the door")

    def test_named_and_unnamed_together(self):
        m = n.compose(v([("Alex", "leaving"), (None, "leaving")]))
        self.assertEqual(m["title"], "🚪 Alex & someone leaving")

    def test_mixed(self):
        m = n.compose(v([("Sam", "arriving"), ("Alex", "leaving")]))
        self.assertEqual(m["title"], "↔️ Sam arriving, Alex leaving")

    def test_round_trips(self):
        self.assertEqual(n.compose(v([("Kim", "out_and_back")]))["title"],
                         "\U0001F501 Kim went out and came back")
        self.assertEqual(n.compose(v([(None, "came_and_left")]))["title"],
                         "\u21a9\ufe0f Someone came and left")

    def test_critical(self):
        unknown = v([(None, "at_door")], night=True)
        self.assertTrue(n.compose(unknown)["critical"])
        self.assertFalse(n.compose(unknown, person_visible=False)["critical"])
        self.assertFalse(n.compose(v([("Kim", "arriving")], night=True))["critical"])


class PhoneReading(unittest.TestCase):
    """A stale GPS fix must not keep a phone home that the router lost."""

    def test_router_away_beats_stale_gps_home(self):
        self.assertFalse(p.phone_home(True, [("gps", "home"), ("router", "not_home")]))

    def test_router_home_keeps_home(self):
        self.assertTrue(p.phone_home(True, [("gps", "home"), ("router", "home")]))

    def test_one_router_home_is_enough(self):
        trackers = [("router", "not_home"), ("router", "home")]
        self.assertTrue(p.phone_home(True, trackers))

    def test_no_router_trusts_the_person(self):
        self.assertTrue(p.phone_home(True, [("gps", "home")]))
        self.assertFalse(p.phone_home(False, [("gps", "not_home")]))

    def test_person_away_stays_away_even_if_router_says_home(self):
        self.assertFalse(p.phone_home(False, [("gps", "not_home"), ("router", "home")]))

    def test_router_with_unusable_state_is_ignored(self):
        self.assertTrue(p.phone_home(True, [("router", "unavailable"), ("gps", "home")]))


class RouterOnlyAway(unittest.TestCase):
    """Wi-Fi lost while GPS says home: airplane mode or really gone? Ask the camera."""

    def lost_wifi(self, at=T):
        h = house()
        h.phone(ALEX, False, at, router_only=True)
        return h

    def test_airplane_mode_with_no_exit_stays_home(self):
        h = self.lost_wifi()
        s = h.status(ALEX, T + 5 * MIN)
        self.assertEqual((s["state"], s["source"]), ("home", "phone"))

    def test_unrecognized_exit_at_that_time_confirms_away(self):
        h = self.lost_wifi()
        visit(h, False, who=None, t=T + 5 * MIN, sensor=False)
        self.assertEqual(h.status(ALEX, T + 10 * MIN)["state"], "away")

    def test_exit_just_before_the_wifi_loss_confirms_away(self):
        h = self.lost_wifi()
        visit(h, False, who=None, t=T - 2 * MIN, sensor=False)
        self.assertEqual(h.status(ALEX, T + 10 * MIN)["state"], "away")

    def test_exit_long_before_does_not_confirm(self):
        h = self.lost_wifi()
        visit(h, False, who=None, t=T - 3600, sensor=False)
        self.assertEqual(h.status(ALEX, T + 10 * MIN)["state"], "home")

    def test_someone_elses_recognized_exit_does_not_confirm(self):
        h = self.lost_wifi()
        visit(h, False, who="person.sam", t=T + MIN, sensor=False)
        self.assertEqual(h.status(ALEX, T + 10 * MIN)["state"], "home")

    def test_gps_leaving_too_makes_it_real_away(self):
        h = self.lost_wifi()
        h.phone(ALEX, False, T + MIN)  # the person entity itself went away
        self.assertEqual(h.status(ALEX, T + 10 * MIN)["state"], "away")

    def test_exits_survive_a_restart(self):
        h = self.lost_wifi()
        visit(h, False, who=None, t=T + MIN, sensor=False)
        again = p.Presence([ALEX], coverage_complete=False, state=h.to_dict())
        self.assertEqual(again.status(ALEX, T + 10 * MIN)["state"], "away")

    def test_away_saved_by_an_older_version_is_doubted_again(self):
        # 0.1.4 stored this phone as plain away: no router_only flag at all
        legacy = {"people": {ALEX: {"phone": {"home": False, "time": T}}}}
        h = p.Presence([ALEX], coverage_complete=False, state=legacy)
        h.phone(ALEX, False, T + 5 * MIN, router_only=True)  # same reading, now flagged
        self.assertEqual(h.status(ALEX, T + 10 * MIN)["state"], "home")


if __name__ == "__main__":
    unittest.main()

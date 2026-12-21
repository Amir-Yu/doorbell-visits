"""Tests for the pure visit logic."""

import importlib.util
import pathlib
import sys
import unittest

_PATH = (
    pathlib.Path(__file__).parents[1]
    / "custom_components/doorbell_visits/analysis.py"
)
_SPEC = importlib.util.spec_from_file_location("analysis", _PATH)
a = importlib.util.module_from_spec(_SPEC)
sys.modules["analysis"] = a
_SPEC.loader.exec_module(a)

MIN_AREA = 60000 / (2560 * 1920)


def raw(eid="e1", x=(0.3, 0.9), y=0.9, start=0.0, end=5.0, sub=None, score=0.8,
        box=(0.3, 0.2, 0.3, 0.6)):
    path = [[[px, y], start + i] for i, px in enumerate(x)]
    return {
        "id": eid, "start_time": start, "end_time": end, "sub_label": sub,
        "data": {"box": list(box), "top_score": score, "path_data": path},
    }


def run(*raws, faces=None):
    return a.analyze([a.parse_event(r, faces) for r in raws], MIN_AREA)


class Direction(unittest.TestCase):
    def test_known_paths(self):
        for first, last, expected in [
            (0.336, 0.903, "arriving"), (0.688, 0.366, "leaving"),
            (0.156, 0.673, "arriving"), (0.268, 0.884, "arriving"),
            (0.876, 0.752, "at_door"), (0.3, 0.4, "passing"),
        ]:
            with self.subTest(first=first, last=last):
                self.assertEqual(run(raw(x=(first, last)))["direction"], expected)

    def test_fragments_use_first_and_last_point(self):
        result = run(raw("a", x=(0.824, 0.7), start=0, end=2),
                     raw("b", x=(0.6, 0.523), start=3, end=5))
        self.assertEqual(result["direction"], "leaving")

    def test_no_points(self):
        self.assertEqual(run(raw(x=()))["direction"], "unknown")


class RoundTrips(unittest.TestCase):
    def test_out_and_back_in_one_track(self):
        result = run(raw(x=(0.62, 0.42, 0.18, 0.39, 0.93)))
        self.assertEqual(result["direction"], "out_and_back")

    def test_came_and_left(self):
        self.assertEqual(run(raw(x=(0.2, 0.9, 0.25)))["direction"], "came_and_left")

    def test_small_wobble_is_not_a_round_trip(self):
        self.assertEqual(run(raw(x=(0.3, 0.6, 0.5, 0.9)))["direction"], "arriving")
        self.assertEqual(run(raw(x=(0.876, 0.7, 0.8)))["direction"], "at_door")

    def test_three_legs_report_the_same_start_and_end(self):
        self.assertEqual(run(raw(x=(0.2, 0.8, 0.4, 0.9)))["direction"], "arriving")

    def test_mirrored_entrance(self):
        events = [a.parse_event(raw(x=(0.38, 0.82, 0.07)))]
        self.assertEqual(a.direction(events, "dx", "dx_negative"), "out_and_back")


class Names(unittest.TestCase):
    def test_tuple_sub_label_and_capitalisation(self):
        self.assertEqual(run(raw(sub=["alex", 0.91]))["names"], ["Alex"])

    def test_two_named_best_is_higher_score(self):
        result = run(raw("a", sub="kim", score=0.7),
                     raw("b", sub="alex", score=0.9, start=1),
                     raw("c", score=0.99, start=20, end=22))
        self.assertEqual(result["names"], ["Kim", "Alex"])
        self.assertEqual(result["best_event_id"], "b")

    def test_face_fallback_only_without_sub_label(self):
        self.assertEqual(run(raw("a"), faces={"a": "sam"})["names"], ["Sam"])
        self.assertEqual(run(raw("a", sub="Robin"), faces={"a": "sam"})["names"], ["Robin"])
        self.assertEqual(run(raw("a"), faces={"other": "sam"})["names"], [])


class People(unittest.TestCase):
    def test_unnamed_fragment_is_same_person(self):
        result = run(raw("a", x=(0.824, 0.5), sub="Robin", start=0, end=3),
                     raw("b", x=(0.5, 0.206), start=4, end=7))
        self.assertEqual(result["people"],
                         [{"name": "Robin", "direction": "leaving", "event_ids": ["a", "b"]}])

    def test_opposite_direction_is_another_person(self):
        result = run(raw("a", x=(0.8, 0.2), sub="alex", start=0, end=3),
                     raw("b", x=(0.45, 0.9), start=4, end=7))
        self.assertEqual(result["direction"], "mixed")
        self.assertEqual([(p["name"], p["direction"]) for p in result["people"]],
                         [("Alex", "leaving"), (None, "arriving")])

    def test_simultaneous_is_another_person(self):
        result = run(raw("a", sub="sam", start=0, end=8), raw("b", start=2, end=9))
        self.assertEqual([p["name"] for p in result["people"]], ["Sam", None])
        self.assertEqual(result["direction"], "arriving")

    def test_brief_overlap_is_same_person(self):
        result = run(raw("a", sub="sam", start=0, end=5), raw("b", start=4.5, end=9))
        self.assertEqual(len(result["people"]), 1)


class SameSpot(unittest.TestCase):
    def test_come_and_go_is_one_person(self):
        result = run(raw("a", x=(0.3, 0.77), start=0, end=15),
                     raw("b", x=(0.75, 0.38), start=19, end=59))
        self.assertEqual(len(result["people"]), 1)
        self.assertEqual(result["direction"], "came_and_left")

    def test_named_and_unnamed_stay_apart_when_simultaneous(self):
        result = run(raw("a", x=(0.3, 0.7), sub="alex", start=0, end=15),
                     raw("b", x=(0.7, 0.2), start=5, end=20))
        self.assertEqual(len(result["people"]), 2)


class Rejection(unittest.TestCase):
    def test_ceiling(self):
        result = run(raw(y=0.29, box=(0.0, 0.0, 0.2, 0.3)))
        self.assertEqual(result, {"rejected": "ceiling"})

    def test_too_small(self):
        self.assertEqual(run(raw(box=(0, 0.5, 0.05, 0.1))), {"rejected": "too_small"})

    def test_false_event_dropped_from_real_visit(self):
        result = run(raw("a", sub="sam"), raw("b", y=0.3, start=1, score=0.99))
        self.assertEqual(result["event_ids"], ["a"])
        self.assertEqual(result["best_event_id"], "a")

    def test_missing_box_is_kept(self):
        self.assertNotIn("rejected", run(raw(box=())))


class Night(unittest.TestCase):
    def test_hours(self):
        self.assertEqual([a.is_night(h, 2, 6) for h in (1, 2, 5, 6)],
                         [False, True, True, False])
        self.assertTrue(a.is_night(23, 22, 6))


class Grouping(unittest.TestCase):
    def setUp(self):
        self.g = a.VisitGrouper()

    def test_first_event_starts_visit(self):
        self.assertTrue(self.g.observe("a", ended=False, now=0))
        self.assertFalse(self.g.observe("a", ended=False, now=1))

    def test_closes_after_ten_quiet_seconds(self):
        self.g.observe("a", ended=False, now=0)
        self.g.observe("a", ended=True, now=10)
        self.assertEqual(self.g.deadline(), 20)
        self.assertIsNone(self.g.collect(now=19.9))
        self.assertEqual(self.g.collect(now=20), ("a", ["a"]))

    def test_short_gap_joins(self):
        self.g.observe("a", ended=False, now=0)
        self.g.observe("a", ended=True, now=2)
        self.assertFalse(self.g.observe("b", ended=False, now=11))
        self.assertEqual(self.g.deadline(), 90)
        self.g.observe("b", ended=True, now=13)
        self.assertEqual(self.g.collect(now=23), ("a", ["a", "b"]))

    def test_overlap_waits_for_all(self):
        self.g.observe("a", ended=False, now=0)
        self.g.observe("b", ended=False, now=1)
        self.g.observe("a", ended=True, now=2)
        self.assertIsNone(self.g.collect(now=30))

    def test_cap_and_no_second_visit(self):
        self.g.observe("a", ended=False, now=0)
        self.assertEqual(self.g.collect(now=90), ("a", ["a"]))
        self.assertFalse(self.g.observe("a", ended=False, now=91))
        self.assertFalse(self.g.observe("a", ended=True, now=95))
        self.assertTrue(self.g.observe("b", ended=False, now=200))

    def test_end_of_unknown_event_is_ignored(self):
        self.assertFalse(self.g.observe("z", ended=True, now=0))
        self.assertIsNone(self.g.deadline())


if __name__ == "__main__":
    unittest.main()

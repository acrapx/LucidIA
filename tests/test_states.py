# The four states, decided by the server (analysis/states.py): the pages show them.
# Run: .venv/bin/python -m unittest discover -s tests
import unittest

from lucidia.analysis import states
from lucidia.contract.profile_contract import ProfileItem


def item(status=None, kind="skill", sources=("scan",), **detail):
    return ProfileItem("extensions", "claude_code", kind, "x", sources=list(sources), status=status, detail=detail)


class StatesTest(unittest.TestCase):
    def test_status_words(self):
        cases = {None: "active", "running": "active", "configured": "active", "stopped": "inactive",
                 "not observed": "inactive", "disabled": "disabled", "off": "disabled", "missing": "problem",
                 "exited (1)": "inactive", "fatal error": "problem"}
        for word, state in cases.items():
            with self.subTest(word=word):
                self.assertEqual(states.of_status(word), state)

    def test_flags_make_a_problem_with_a_reason(self):
        self.assertEqual(states.of_item(item(declared_more_than_once=True)), ("problem", "declared twice"))
        self.assertEqual(states.of_item(item("running", kind="runtime", not_captured=True)), ("problem", "not through the proxy"))
        self.assertEqual(states.of_item(item(kind="hook", seen={"failed": 3})), ("problem", "fails"))
        self.assertEqual(states.of_item(item("missing")), ("problem", "missing"))

    def test_turned_off_wins_over_a_flag(self):
        self.assertEqual(states.of_item(item("disabled", declared_more_than_once=True)), ("disabled", None))

    def test_plain(self):
        self.assertEqual(states.of_item(item("running")), ("active", None))
        self.assertEqual(states.of_item(item("stopped")), ("inactive", None))


if __name__ == "__main__":
    unittest.main()

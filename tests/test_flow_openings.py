# Where a session opens on the session page (analysis/flow.py): a run of the harness's opening hooks right after your
# message, before any call answers it, belongs to that message (an editor starts the harness on the first message);
# later, or with no message before it, it opens the session again. Events built by hand, no database.
# Run: .venv/bin/python -m unittest discover -s tests
import unittest

from lucidia.analysis.flow import _Builder

OPENING = {"trigger": "SessionStart"}


def event(seq, kind, at, **extra):
    return {"seq": seq, "event": kind, "client": "claude_code", "raw_ref": f"r{seq}", "started_at": at, **extra}


def hook(seq, at, source="startup"):
    return event(seq, "hook", at, name="LoadContext", detail={"trigger": f"SessionStart:{source}"})


def build(events):
    builder = _Builder({}, OPENING)
    for order, e in enumerate(events):
        builder.add({**e, "order": order})
    return builder.finish()


class OpeningsTest(unittest.TestCase):
    def test_harness_started_by_the_message_is_no_new_session(self):
        # session bf20beea (2026-11-13): opened in VS Code at 09:40, message at 10:30:37, the CLI starts with it
        items = build([
            hook(1, "2026-11-13T08:40:51+00:00"),
            event(2, "prompt", "2026-11-13T09:30:37.100+00:00", event_id="p1", chars=10),
            hook(3, "2026-11-13T09:30:37.100+00:00"),
            event(4, "model_turn", "2026-11-13T09:30:57+00:00", request_id="req1", name="text"),
        ])
        self.assertEqual([x["node"] for x in items], ["opening", "exchange"])
        exchange = items[1]
        self.assertIsNotNone(exchange["prompt"])  # the reply is the message's, not a card with no message
        self.assertEqual([c["node"] for c in exchange["children"]], ["prompt", "call"])
        self.assertIn(3, [c["seq"] for c in exchange["prompt"]["children"]])

    def test_resume_stamped_just_before_the_message(self):
        # session bf20beea at 11:38:52: the resume hook stamped 1 ms before the message, chained after it
        items = build([
            event(1, "prompt", "2026-11-13T11:38:52.322+00:00", event_id="p1"),
            hook(2, "2026-11-13T11:38:52.321+00:00", "resume"),
            event(3, "model_turn", "2026-11-13T11:38:58+00:00", request_id="req1", name="text"),
        ])
        self.assertEqual([x["node"] for x in items], ["exchange"])
        self.assertEqual([c["node"] for c in items[0]["children"]], ["prompt", "call"])

    def test_resume_later_opens_the_session_again(self):
        items = build([
            event(1, "prompt", "2026-11-13T09:00:00+00:00", event_id="p1"),
            event(2, "model_turn", "2026-11-13T09:00:05+00:00", request_id="req1", name="text"),
            hook(3, "2026-11-13T09:00:06+00:00", "resume"),  # after a call: a real reopening
            event(4, "prompt", "2026-11-13T09:05:00+00:00", event_id="p2"),
        ])
        self.assertEqual([x["node"] for x in items], ["exchange", "opening", "exchange"])

    def test_opening_long_after_a_message_still_opens(self):
        items = build([
            event(1, "prompt", "2026-11-13T09:00:00+00:00", event_id="p1"),
            hook(2, "2026-11-13T09:10:00+00:00", "resume"),  # no call answered, but ten minutes later
        ])
        self.assertEqual([x["node"] for x in items], ["exchange", "opening"])


if __name__ == "__main__":
    unittest.main()

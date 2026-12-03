# The provenance of what a harness sends (by, why, when, from, stack): every "when" of every harness's knowledge has
# its typed frequency ("freq"), one of clients.base.FREQUENCIES, so the pages show a mark instead of guessing from text.
# Run: .venv/bin/python -m unittest discover -s tests
import unittest

from lucidia.clients import CLIENTS
from lucidia.clients.base import FREQUENCIES


def origins(value, path=""):
    """Every dict of a knowledge that says when its text is sent."""
    if isinstance(value, dict):
        if isinstance(value.get("when"), str):
            yield path, value
        for key, child in value.items():
            yield from origins(child, f"{path}/{key}")
    elif isinstance(value, (list, tuple)):
        for i, child in enumerate(value):
            yield from origins(child, f"{path}/{i}")


class ProvenanceTest(unittest.TestCase):
    def test_every_when_has_a_known_frequency(self):
        found = 0
        for client in CLIENTS.values():
            for path, origin in origins(client.knowledge):
                found += 1
                with self.subTest(client=client.id, path=path):
                    self.assertIn(origin.get("freq"), FREQUENCIES)
        self.assertGreater(found, 0)


if __name__ == "__main__":
    unittest.main()

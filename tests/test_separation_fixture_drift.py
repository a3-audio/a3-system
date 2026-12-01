# SPDX-FileCopyrightText: 2026 Raphael Eismann
# SPDX-License-Identifier: GPL-3.0-or-later
"""The separation API v1 fixtures: a3-tunes keeps a copy of a3-stem-separator's.

The server (a3-stem-separator, service/api-v1/examples) and the client (a3-tunes,
tests/fixtures/separation-api-v1) are tested against the same JSON files. Neither repo can see
the other; the umbrella has both submodules, so it is where a drift shows.

Run with:  python3 -m unittest discover -s tests
"""

import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SERVER = REPO / "a3-stemdeck" / "a3-stem-separator" / "service" / "api-v1" / "examples"
CLIENT = REPO / "a3-tunes" / "tests" / "fixtures" / "separation-api-v1"


def fixtures(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(folder.glob("*.json"))}


class SeparationFixtureDrift(unittest.TestCase):
    def setUp(self):
        # A checkout without the submodules, or pins from before the copy existed, has nothing to compare.
        for folder in (SERVER, CLIENT):
            if not folder.is_dir():
                self.skipTest(f"{folder.relative_to(REPO)} is not checked out at this pin")

    def test_both_sides_have_the_same_files(self):
        self.assertEqual(sorted(fixtures(SERVER)), sorted(fixtures(CLIENT)))

    def test_every_file_is_byte_for_byte_the_same(self):
        server, client = fixtures(SERVER), fixtures(CLIENT)
        different = [name for name in sorted(server) if name in client and server[name] != client[name]]
        self.assertEqual(different, [], "copy a3-stem-separator's service/api-v1/examples to "
                                        "a3-tunes/tests/fixtures/separation-api-v1 (and adapt the client)")


if __name__ == "__main__":
    unittest.main()

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "receiver"))
from meet_names import vote


class VoteTests(unittest.TestCase):
    def test_a_voice_is_whoever_held_the_floor_longest_while_it_spoke(self):
        turns = [("A", 0, 10), ("A", 40, 50), ("B", 20, 30), ("C", 100, 101)]
        # Meet's entries run up to 30 seconds and overlap one another, so a voice only wins on the total.
        entries = [("xavier", 0, 8), ("ashley", 22, 35), ("xavier", 38, 60), ("yung", 0, 60)]
        self.assertEqual(vote(turns, entries, exclude={"yung"}), {"A": "xavier", "B": "ashley"})
        # Without the exclusion the user, who spoke over everything, would take every voice.
        self.assertEqual(vote(turns, entries), {"A": "yung", "B": "yung"})


if __name__ == "__main__":
    unittest.main()

"""O painel do review relê o diff quando o worker o grava depois de o painel abrir."""
import unittest

import review_store as store
from isolated import fresh_state

from review.ui import StandaloneUi


class LateDiffTest(unittest.TestCase):
    def setUp(self):
        fresh_state()

    def test_index_reloaded_after_worker_writes_diff(self):
        pr = {"owner": "o", "repo": "r", "number": 1, "title": "t", "head": "abc", "base": "main",
              "author": "a", "own": False, "draft": False, "url": "u"}
        run = store.create_run(pr, "padrão", "review-test")
        ui = StandaloneUi(run)
        self.assertEqual({}, ui.index)
        store.write_json(run / "diff.json", {"src/x.py": {"status": "modified", "binary": False, "additions": 2,
                                                          "deletions": 1, "lines": {}}})
        ui.changed()
        self.assertIn("src/x.py", ui.index)


if __name__ == "__main__":
    unittest.main()

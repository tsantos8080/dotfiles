"""Formatação de autoria, revisões e checks (painéis 1 e 5) e a busca do painel 1."""

import unittest
from unittest import mock

from review import home, prmeta

VIEW = {
    "author": {"login": "ana"}, "headRefName": "feat/cupons", "baseRefName": "main",
    "latestReviews": [
        {"author": {"login": "bruno"}, "state": "APPROVED"},
        {"author": {"login": "carla"}, "state": "CHANGES_REQUESTED"},
        {"author": {"login": "davi"}, "state": "COMMENTED"},
        {"author": {"login": "eva"}, "state": "APPROVED"},   # pediram de novo: volta a pendente
        {"author": {"login": "ana"}, "state": "COMMENTED"},  # a autora respondendo não é reviewer
    ],
    "reviewRequests": [{"__typename": "User", "login": "eva"}, {"__typename": "User", "login": "fabio"},
                       {"__typename": "Team", "slug": "financeiro", "name": "Financeiro"}],
    "comments": [{"author": {"login": "gil"}}, {"author": {"login": "ana"}},
                 {"author": {"login": "github-actions[bot]"}}, {"author": {"login": "bruno"}}],
    "statusCheckRollup": [
        {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"},
        {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"},
        {"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""},
        {"__typename": "StatusContext", "state": "PENDING"},
        {"__typename": "StatusContext", "state": "SUCCESS"},
    ],
}


class AuthorAndReviewersTest(unittest.TestCase):
    def test_author_line(self):
        self.assertEqual("@ana · feat/cupons → main", prmeta.author_line(VIEW))
        self.assertEqual("@x", prmeta.author_line({}, "x"))  # cache antigo: só o autor da busca
        self.assertEqual("", prmeta.author_line({}))

    def test_reviewers_marks_and_order(self):
        self.assertEqual([("bruno", "approved"), ("carla", "changes"), ("davi", "commented"), ("gil", "commented"),
                          ("eva", "pending"), ("fabio", "pending"), ("financeiro", "pending")],
                         prmeta.reviewers(VIEW))
        self.assertEqual([("✓", "green"), ("!", "red"), ("💬", ""), ("○", "yellow")],
                         [prmeta.REVIEW_MARK[k] for k in ("approved", "changes", "commented", "pending")])

    def test_checks(self):
        total = prmeta.checks(VIEW["statusCheckRollup"])
        self.assertEqual({"passing": 3, "failing": 1, "pending": 2}, total)
        self.assertEqual(["✓ 3 passando", "× 1 falhando", "○ 2 pendentes"], [t for t, _ in prmeta.checks_text(total)])
        self.assertEqual([("sem checks", "dim")], prmeta.checks_text(prmeta.checks([])))
        self.assertEqual([], prmeta.checks_text(prmeta.checks(None)))  # campo não veio: a linha some

    def test_row_badges(self):
        self.assertEqual([("class:review.approved", "✓2"), ("class:review.changes", "!1")], prmeta.row_badges(2, 1))
        self.assertEqual([], prmeta.row_badges(0, 0))


class SearchTest(unittest.TestCase):
    def test_graphql_search_brings_review_counts(self):
        node = {"number": 7, "title": "fix", "url": "u", "isDraft": False, "author": {"login": "ana"},
                "repository": {"name": "app", "owner": {"login": "org"}},
                "latestReviews": {"nodes": [{"state": "APPROVED"}, {"state": "APPROVED"},
                                            {"state": "CHANGES_REQUESTED"}, {"state": "COMMENTED"}]}}
        calls = []

        def graphql(query, **variables):
            calls.append(variables)
            return {"search": {"issueCount": 40, "nodes": [node, {}]}}  # {} = uma issue, que sai da lista

        with mock.patch.object(home.github, "graphql", graphql):
            found = home.search(home.Section("Para mim", "is:pr is:open", limit=20))
        self.assertEqual([{"q": "is:pr is:open sort:updated-desc", "n": 20}], calls)
        self.assertEqual(40, found["total"])
        self.assertEqual([{"owner": "org", "repo": "app", "number": 7, "title": "fix", "url": "u", "author": "ana",
                           "draft": False, "approvals": 2, "changes": 1}], found["items"])

    def test_old_cache_without_review_fields_loads_clean(self):
        item = home.item_from({"owner": "o", "repo": "r", "number": 1, "title": "t", "url": "u", "author": "a",
                               "draft": False, "unknown": 1})
        self.assertEqual((0, 0), (item.approvals, item.changes))


if __name__ == "__main__":
    unittest.main()

import unittest

from app.db import connect, init_db, seed
from app.health import check_all, check_health, recover, simulate_failure
from app.incidents import list_incidents
from app.knowledge import articles_for_incident, create_article, search_articles
from app.logs import add_log, error_summary, search_logs
from app.queries import list_queries, run_query


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        init_db(self.conn)
        seed(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_check_all_seeded_services(self):
        results = check_all(self.conn)
        self.assertEqual(len(results), 5)
        by_name = {r["service"]: r for r in results}
        self.assertEqual(by_name["checkout-api"]["status"], "healthy")
        self.assertEqual(by_name["inventory-sync"]["status"], "degraded")

    def test_simulate_down_opens_p1_and_logs(self):
        before = len(list_incidents(self.conn))
        result = simulate_failure(self.conn, "auth-service", "down")
        self.assertEqual(result["health"]["status"], "down")
        self.assertEqual(result["incident"]["severity"], "P1")
        self.assertEqual(len(list_incidents(self.conn)), before + 1)
        logs = search_logs(self.conn, query="SIMULATED FAILURE")
        self.assertTrue(any("auth-service" in log["message"] for log in logs))

    def test_simulate_degraded_without_incident_then_recover(self):
        before = len(list_incidents(self.conn))
        result = simulate_failure(self.conn, "checkout-api", "degraded",
                                  open_incident=False)
        self.assertEqual(result["health"]["status"], "degraded")
        self.assertIsNone(result["incident"])
        self.assertEqual(len(list_incidents(self.conn)), before)
        recovered = recover(self.conn, "checkout-api")
        self.assertEqual(recovered["health"]["status"], "healthy")
        self.assertEqual(check_health(self.conn, "checkout-api")["status"], "healthy")

    def test_health_validation(self):
        with self.assertRaises(ValueError):
            simulate_failure(self.conn, "checkout-api", "exploded")
        with self.assertRaises(ValueError):
            check_health(self.conn, "no-such-service")


class LogTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        init_db(self.conn)
        seed(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_search_by_text_level_and_service(self):
        self.assertTrue(search_logs(self.conn, query="502"))
        errors = search_logs(self.conn, level="ERROR")
        self.assertTrue(errors)
        self.assertTrue(all(log["level"] == "ERROR" for log in errors))
        svc = search_logs(self.conn, service_name="auth-service")
        self.assertTrue(all(log["service_name"] == "auth-service" for log in svc))

    def test_add_log_and_validation(self):
        added = add_log(self.conn, message="manual test log line", level="WARN",
                        service_name="checkout-api", source="tests")
        self.assertEqual(added["level"], "WARN")
        self.assertTrue(search_logs(self.conn, query="manual test log"))
        with self.assertRaises(ValueError):
            add_log(self.conn, message="x", level="LOUD")
        with self.assertRaises(ValueError):
            search_logs(self.conn, level="LOUD")

    def test_error_summary(self):
        summary = error_summary(self.conn)
        self.assertTrue(summary)
        self.assertTrue(all(row["level"] in ("ERROR", "CRITICAL") for row in summary))


class KnowledgeAndQueryTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        init_db(self.conn)
        seed(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_kb_search_and_create(self):
        self.assertTrue(search_articles(self.conn, query="502"))
        self.assertTrue(search_articles(self.conn, category="data"))
        created = create_article(self.conn, title="New runbook", body="steps",
                                 category="application", tags="demo")
        self.assertTrue(search_articles(self.conn, query="New runbook"))
        self.assertEqual(created["title"], "New runbook")

    def test_articles_for_incident(self):
        incident = list_incidents(self.conn, category="data")[0]
        articles = articles_for_incident(self.conn, incident)
        self.assertTrue(any(a["category"] == "data" for a in articles))

    def test_named_queries_all_run(self):
        names = [q["name"] for q in list_queries()]
        self.assertGreaterEqual(len(names), 8)
        for name in names:
            rows = run_query(self.conn, name)  # must not raise
            self.assertIsInstance(rows, list)
        breaches = run_query(self.conn, "sla-breaches")
        self.assertTrue(breaches)  # seeded data contains breaches on purpose
        with self.assertRaises(ValueError):
            run_query(self.conn, "drop-everything")


if __name__ == "__main__":
    unittest.main()

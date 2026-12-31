import csv
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from app import analytics, server
from app.db import connect, init_db, seed


class AnalyticsExportTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        init_db(self.conn)
        seed(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_summary_shape(self):
        summary = analytics.summary(self.conn)
        self.assertEqual(summary["total_incidents"], 8)
        self.assertGreater(summary["open_incidents"], 0)
        self.assertGreaterEqual(summary["sla_breached_incidents"], 1)
        self.assertIsNotNone(summary["mttr_hours"])
        self.assertTrue(summary["by_severity"])
        self.assertTrue(summary["by_service"])
        self.assertTrue(summary["by_month"])

    def test_csv_export_parses(self):
        for name in analytics.export_names():
            text = analytics.export_csv(self.conn, name)
            rows = list(csv.reader(io.StringIO(text)))
            self.assertGreaterEqual(len(rows), 1, name)  # header at minimum
        incidents_csv = analytics.export_csv(self.conn, "incidents")
        self.assertEqual(len(list(csv.DictReader(io.StringIO(incidents_csv)))), 8)
        view_csv = analytics.export_csv(self.conn, "v_incident_summary_by_month")
        self.assertIn("month", view_csv.splitlines()[0])

    def test_export_validation(self):
        with self.assertRaises(ValueError):
            analytics.export_csv(self.conn, "users; DROP TABLE incidents")


class ServerTests(unittest.TestCase):
    """Smoke-test the real HTTP server on an ephemeral port with a temp DB."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        db_path = os.path.join(cls.tmp.name, "test.db")
        cls.httpd = server.serve(db_path, host="127.0.0.1", port=0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}",
                                    timeout=5) as resp:
            return resp.status, resp.headers.get_content_type(), resp.read().decode()

    def _post(self, path, payload):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())

    def test_dashboard_and_pages_render(self):
        for path in ("/", "/incidents", "/health", "/logs?q=502", "/kb?q=502",
                     "/analytics"):
            status, content_type, body = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(content_type, "text/html", path)
            self.assertIn("<html", body, path)

    def test_json_api_incident_lifecycle(self):
        status, created = self._post("/api/incidents", {
            "title": "API test incident", "severity": "P2",
            "service_name": "checkout-api"})
        self.assertEqual(status, 201)
        status, _, body = self._get(f"/api/incidents/{created['id']}")
        self.assertEqual(json.loads(body)["title"], "API test incident")
        status, resolved = self._post(f"/api/incidents/{created['id']}/resolve", {
            "resolution": "done", "root_cause": "test"})
        self.assertEqual(resolved["status"], "resolved")

    def test_json_api_health_simulation_and_export(self):
        status, result = self._post("/api/health/simulate", {
            "service": "notification-worker", "mode": "degraded",
            "open_incident": False})
        self.assertEqual(result["health"]["status"], "degraded")
        self._post("/api/health/recover", {"service": "notification-worker"})
        status, content_type, body = self._get("/export/incidents.csv")
        self.assertEqual(status, 200)
        self.assertEqual(content_type, "text/csv")
        self.assertIn("severity", body.splitlines()[0])
        status, _, body = self._get("/api/analytics")
        self.assertIn("by_severity", json.loads(body))
        status, _, body = self._get("/api/queries/sla-breaches")
        self.assertIsInstance(json.loads(body), list)

    def test_not_found_and_bad_request(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/incidents/99999")
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/api/incidents", {"title": ""})
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main()

import unittest
from datetime import datetime, timedelta

from app.db import connect, init_db, seed
from app.incidents import (
    apply_escalations, create_incident, delete_incident, escalation_for,
    get_incident, is_breached, list_incidents, resolve_incident, sla_due,
    update_incident,
)

BASE = datetime(2026, 1, 5, 9, 0, 0)


class IncidentCrudTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        init_db(self.conn)
        seed(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_seed_is_idempotent(self):
        result = seed(self.conn)
        self.assertFalse(result["seeded"])
        self.assertEqual(len(list_incidents(self.conn)), 8)

    def test_create_and_get(self):
        created = create_incident(
            self.conn, title="API errors spiking", severity="P2",
            service_name="checkout-api", reporter="sam", assignee="jas",
            created_at=BASE)
        self.assertEqual(created["status"], "open")
        self.assertEqual(created["service_name"], "checkout-api")
        fetched = get_incident(self.conn, created["id"], now=BASE)
        self.assertEqual(fetched["title"], "API errors spiking")

    def test_create_validation(self):
        with self.assertRaises(ValueError):
            create_incident(self.conn, title="")
        with self.assertRaises(ValueError):
            create_incident(self.conn, title="x", severity="P9")
        with self.assertRaises(ValueError):
            create_incident(self.conn, title="x", service_name="no-such-service")

    def test_update_and_resolve(self):
        created = create_incident(self.conn, title="Slow reports", severity="P3",
                                  created_at=BASE)
        updated = update_incident(self.conn, created["id"], status="in_progress",
                                  assignee="jas", now=BASE + timedelta(hours=1))
        self.assertEqual(updated["status"], "in_progress")
        resolved = resolve_incident(
            self.conn, created["id"], resolution="Added index",
            root_cause="Missing index", now=BASE + timedelta(hours=3))
        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(resolved["root_cause"], "Missing index")
        self.assertFalse(resolved["sla_breached"])

    def test_update_rejects_unknown_field_and_bad_status(self):
        created = create_incident(self.conn, title="x", created_at=BASE)
        with self.assertRaises(ValueError):
            update_incident(self.conn, created["id"], password="nope")
        with self.assertRaises(ValueError):
            update_incident(self.conn, created["id"], status="banana")
        with self.assertRaises(ValueError):
            update_incident(self.conn, 99999, status="open")

    def test_severity_change_rebases_sla(self):
        created = create_incident(self.conn, title="x", severity="P4", created_at=BASE)
        self.assertEqual(created["sla_due_at"], "2026-01-08 09:00:00")
        upgraded = update_incident(self.conn, created["id"], severity="P1", now=BASE)
        self.assertEqual(upgraded["sla_due_at"], "2026-01-05 13:00:00")

    def test_delete(self):
        created = create_incident(self.conn, title="temp", created_at=BASE)
        self.assertTrue(delete_incident(self.conn, created["id"]))
        self.assertFalse(delete_incident(self.conn, created["id"]))
        self.assertIsNone(get_incident(self.conn, created["id"]))

    def test_list_filters(self):
        open_p3 = list_incidents(self.conn, status="open", severity="P3")
        self.assertTrue(open_p3)
        self.assertTrue(all(i["severity"] == "P3" for i in open_p3))
        by_service = list_incidents(self.conn, service_name="checkout-api")
        self.assertTrue(all(i["service_name"] == "checkout-api" for i in by_service))
        breached = list_incidents(self.conn, breached_only=True)
        self.assertTrue(breached)
        self.assertTrue(all(i["sla_breached"] for i in breached))


class SlaAndEscalationTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")
        init_db(self.conn)
        seed(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_sla_windows(self):
        self.assertEqual(sla_due("P1", BASE), BASE + timedelta(hours=4))
        self.assertEqual(sla_due("P2", BASE), BASE + timedelta(hours=8))
        self.assertEqual(sla_due("P3", BASE), BASE + timedelta(hours=24))
        self.assertEqual(sla_due("P4", BASE), BASE + timedelta(hours=72))
        with self.assertRaises(ValueError):
            sla_due("urgent", BASE)

    def test_breach_detection_open_and_resolved_late(self):
        created = create_incident(self.conn, title="late", severity="P1", created_at=BASE)
        self.assertFalse(is_breached(created, now=BASE + timedelta(hours=3)))
        self.assertTrue(is_breached(created, now=BASE + timedelta(hours=5)))
        resolved = resolve_incident(self.conn, created["id"],
                                    now=BASE + timedelta(hours=6))
        self.assertTrue(resolved["sla_breached"])

    def test_escalation_rules(self):
        p1 = create_incident(self.conn, title="down", severity="P1", created_at=BASE)
        self.assertEqual(p1["escalation_level"], "L2")
        level, _ = escalation_for(p1, now=BASE + timedelta(minutes=30))
        self.assertEqual(level, "L2")
        level, reason = escalation_for(p1, now=BASE + timedelta(hours=3, minutes=30))
        self.assertEqual(level, "L3")  # >=75% of 4h window
        self.assertIn("75%", reason)
        level, _ = escalation_for(p1, now=BASE + timedelta(hours=5))
        self.assertEqual(level, "management")

        p3 = create_incident(self.conn, title="minor", severity="P3", created_at=BASE)
        level, _ = escalation_for(p3, now=BASE + timedelta(hours=2))
        self.assertEqual(level, "L1")
        level, _ = escalation_for(p3, now=BASE + timedelta(hours=30))
        self.assertEqual(level, "L3")

        resolved = resolve_incident(self.conn, p3["id"], now=BASE + timedelta(hours=1))
        level, _ = escalation_for(resolved, now=BASE + timedelta(days=9))
        self.assertEqual(level, resolved["escalation_level"])

    def test_apply_escalations_records_changes_once(self):
        old = create_incident(self.conn, title="old P2", severity="P2",
                              created_at=BASE - timedelta(days=2))
        changes = apply_escalations(self.conn, now=BASE)
        mine = [c for c in changes if c["incident_id"] == old["id"]]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["to_level"], "management")
        # Second sweep: already at top level, no duplicate escalation rows.
        changes2 = apply_escalations(self.conn, now=BASE)
        self.assertFalse([c for c in changes2 if c["incident_id"] == old["id"]])
        count = self.conn.execute(
            "SELECT COUNT(*) FROM escalations WHERE incident_id = ?", (old["id"],)
        ).fetchone()[0]
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()

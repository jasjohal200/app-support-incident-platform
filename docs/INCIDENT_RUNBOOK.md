# Incident runbook

How incidents are handled in this platform, plus worked root cause analysis
(RCA) examples based on the seeded synthetic incidents. Names, services and
data are made up for demonstration.

## Severity and SLA policy

| Severity | Meaning | Resolution SLA | Starts at |
|---|---|---|---|
| P1 | Critical: service down / many users affected | 4 hours | L2 |
| P2 | Major: key function broken or badly degraded | 8 hours | L1 |
| P3 | Minor: workaround exists | 24 hours | L1 |
| P4 | Low: cosmetic, how-to, small request | 72 hours | L1 |

Changing severity re-bases the SLA clock from the original creation time, so
upgrading an old P4 to P1 can immediately breach — that is intentional, it
reflects how long the user has actually been waiting.

## Escalation rules

Implemented in `app/incidents.py` (`escalation_for`, `apply_escalations`) and
runnable as a sweep: `python3 -m app escalate` or `POST /api/escalations/run`.

1. SLA breached + P1/P2 → **management**
2. SLA breached + P3/P4 → **L3**
3. ≥75% of SLA window used + P1 → **L3** (warn before breach)
4. ≥75% of SLA window used + P2 → **L2**
5. P1 open more than 1 hour → at least **L2**
6. Otherwise → standard handling (P1 starts at L2, everything else L1)

Every escalation is recorded in the `escalations` table with the reason, so
the audit trail shows *why* an incident moved, not just that it did.

## Standard triage flow

1. **Confirm impact.** Check `/health` (or `python3 -m app health check`) and
   recent ERROR/CRITICAL logs (`python3 -m app query recent-errors`).
2. **Classify.** Set severity by user impact, not by how interesting the bug
   is. Assign an owner; unassigned P1/P2s show up in `unassigned-open`.
3. **Search the knowledge base** for the category/symptoms before debugging
   from scratch (`/kb?q=...`). The incident page suggests matching articles.
4. **Investigate with SQL.** `top-error-services`, `sla-at-risk` and the
   log search narrow down where and when it started.
5. **Mitigate first, fix second.** Rollback / restart / workaround to restore
   service, then root-cause. Record both on the incident.
6. **Resolve with evidence.** Resolution + root cause fields filled in,
   health checks green, error logs back to baseline.
7. **RCA for P1/P2** (and repeat P3s). See examples below.

## Simulated failure drill (game day)

You can rehearse the whole flow without breaking anything real:

```bash
python3 -m app seed --force
python3 -m app health simulate auth-service --mode down   # opens a P1 + logs
python3 -m app incidents list --status open
python3 -m app logs search --query "SIMULATED"
python3 -m app health recover auth-service
python3 -m app incidents resolve <id> --resolution "Service recovered" \
    --root-cause "Simulated failure drill"
```

## Example RCA 1: Checkout API returning 502 (seeded P1)

- **Summary:** checkout-api returned HTTP 502 for all customers after a
  release. Resolved in 2.5 hours, inside the 4-hour P1 SLA.
- **Impact:** customers could not complete checkout; no orders were lost or
  duplicated (requests failed cleanly at the gateway).
- **Timeline (relative):** T+0 release deployed → T+5m health check degraded,
  ERROR logs "upstream checkout pool empty" → T+15m P1 opened, escalated to
  L2 → T+60m config change identified as trigger → T+2h rollback complete →
  T+2.5h error rate at baseline, incident resolved.
- **Root cause:** a bad configuration value shipped with the release emptied
  the upstream connection pool, so the gateway had no healthy instance to
  route to.
- **Detection gap:** health checks existed but the alert threshold needed
  several consecutive failures; the first signal was user reports.
- **Corrective actions:** validate config in CI before deploy; alert on first
  failed health check for P1 services; add a post-deploy smoke check of the
  checkout path; KB article "Checkout returns HTTP 502 after deploy" updated.

## Example RCA 2: Login failures from clock drift (seeded P2)

- **Summary:** users could not log in; auth-service logged "token expired"
  immediately after issuing tokens. Resolved in 6 hours, inside the 8-hour
  P2 SLA.
- **Impact:** new logins failed intermittently (one node affected); existing
  sessions kept working.
- **Timeline:** T+0 patching window → T+30m login failure rate WARN in logs →
  T+1h P2 opened → T+3h clock skew found on one auth node → T+5h time resync
  and node returned to pool → T+6h failure rate normal, resolved.
- **Root cause:** clock drift on one auth node after patching made freshly
  issued tokens look expired to correctly-synced nodes.
- **Detection gap:** no monitoring on clock offset; token errors were treated
  as user error at first.
- **Corrective actions:** alert on NTP offset; include clock check in the
  post-patch checklist; KB article "Users cannot log in: token expiry errors".

## Example RCA 3: Notification queue backlog (seeded P3)

- **Summary:** email/SMS notifications delayed by a growing queue backlog.
  Resolved in 10 hours, inside the 24-hour P3 SLA.
- **Impact:** notifications delayed, none lost.
- **Root cause:** one malformed ("poison") message crashed the worker on
  every retry, blocking everything behind it.
- **Corrective actions:** quarantine messages after 5 failed retries (now in
  the KB article), alert on queue depth, replay in batches after a fix.

## Writing a good RCA

Blameless and evidence-based: summary, timeline, impact, root cause,
detection gap, corrective actions with owners. Link the incident, the logs
and the health checks that support each claim. The KB includes a short
template article: "How to write a root cause analysis (RCA)".

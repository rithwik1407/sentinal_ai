"""Drive a few incidents end to end through the API (useful for demos and screenshots).

    python scripts/demo.py            # backend must be running on http://localhost:8000
"""

import sys
import time

import httpx

API = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
c = httpx.Client(base_url=API, timeout=30, headers={"X-Actor": "demo-operator"})


def wait(pred, timeout=120, every=1.0):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(every)
    raise TimeoutError


def latest_open(service):
    for i in c.get("/api/incidents").json():
        if i["service"] == service and i["status"] not in ("resolved", "escalated", "failed"):
            return i
    return None


def run(fault, service, decision="approve", report=None):
    c.post("/api/simulator/reset")
    time.sleep(3)
    c.post("/api/simulator/trigger", json={"fault_type": fault, "service": service})
    if report:  # some faults never cross alert thresholds; a user reports them instead
        time.sleep(20)
        c.post("/api/incidents", json={"title": report, "service": service, "severity": "SEV-3",
                                       "description": "Reported by customer support.", "investigate": True})
    inc = wait(lambda: latest_open(service), 90)
    print(f"{fault:26s} -> {inc['id']} opened: {inc['title']}")
    final = wait(lambda: (lambda d: d if d["status"] in ("awaiting_approval", "escalated", "failed", "resolved") else None)(
        c.get(f"/api/incidents/{inc['id']}").json()), 120)
    if final["status"] == "awaiting_approval":
        apr = [a for a in final["approvals"] if a["status"] == "pending"][0]
        c.post(f"/api/approvals/{apr['id']}/{decision}", json={"note": "demo"})
        final = wait(lambda: (lambda d: d if d["status"] in ("escalated", "failed", "resolved") and not d["running"] else None)(
            c.get(f"/api/incidents/{inc['id']}").json()), 180)
    print(f"{'':26s}    {final['status']} · root cause {final['root_cause']}")


if __name__ == "__main__":
    only = sys.argv[2:] if len(sys.argv) > 2 else None
    plan = [("db_connection_exhaustion", "orders-api", "approve", None),
            ("bad_deployment", "payments-api", "approve", None),
            ("high_latency", "payments-api", "approve", None),
            ("memory_exhaustion", "checkout-api", "reject", None),
            ("cache_inconsistency", "checkout-api", "approve", "Customers report wrong order totals at checkout")]
    for fault, service, decision, report in plan:
        if only is None or fault in only:
            run(fault, service, decision, report)
    c.post("/api/simulator/reset")

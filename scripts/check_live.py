"""Loads the November files into a running copy of the app, replays the webhooks, and checks the answers.

    python scripts/check_live.py https://your-app.example.com
    python scripts/check_live.py https://your-app.example.com --skip-webhooks

Reads APP_PASSWORD, SHARED_PASSWORD and WEBHOOK_SECRET from .env. Safe to run again: nothing is counted twice.
"""
import argparse
import subprocess
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).parent.parent
DATA = ROOT / "02-pack/02-payment-reconciliation/data"
MONTH = {"month": "2026-11"}
# Not the emitter's default (7), so a reviewer's own run sends events the app has not seen.
SEED = "8"


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}{'  ' + detail if detail else ''}", flush=True)
    if not ok:
        sys.exit("Stopped at the first failure.")


def check_answers(http: httpx.Client, when: str) -> None:
    http.post("/api/runs", params=MONTH).raise_for_status()
    summary = http.get("/api/summary", params=MONTH).raise_for_status().json()
    totals = summary["totals"]
    check(f"Every rupee adds up {when}", float(totals["difference"]) == 0,
          f"expected {totals['expected']}, received {totals['received']}, difference {totals['difference']}")
    csv = http.get("/api/exceptions.csv", params=MONTH).raise_for_status().text
    saved = (ROOT / "output/exceptions.csv").read_text(encoding="utf-8")
    check(f"Problems match output/exceptions.csv {when}", csv.splitlines() == saved.splitlines(),
          f"{summary['exceptions']} problems")


def check_shared(url: str, password: str) -> None:
    with httpx.Client(base_url=url, timeout=90) as shared:
        r = shared.post("/login", data={"username": "finance@example.com", "password": password})
        check("Shared account works", r.status_code == 303)
        check("Shared account sees November", shared.get("/api/summary", params=MONTH).json().get("exceptions") == 51)
        check("Shared account can open uploads", "data-upload" in shared.get("/upload").text)
        r = shared.post("/api/reset", json={"confirm": "DELETE"})
        check("Shared account cannot clear the data", r.status_code == 403)


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("url")
    args.add_argument("--skip-webhooks", action="store_true")
    a = args.parse_args()
    env = dotenv_values(ROOT / ".env")
    url = a.url.rstrip("/")
    with httpx.Client(base_url=url, timeout=90) as http:
        check("App is up", http.get("/health").status_code == 200)
        r = http.post("/login", data={"username": "admin", "password": env.get("APP_PASSWORD") or ""})
        check("Admin login works", r.status_code == 303)
        if url.startswith("https"):
            check("Login cookie is HTTPS only", "secure" in r.headers["set-cookie"].lower())
        files = [("files", (p.name, p.read_bytes(), "text/csv")) for p in sorted(DATA.glob("*.csv"))]
        results = http.post("/api/uploads", files=files).raise_for_status().json()["files"]
        errors = [f"{x['file']}: {x['error']}" for x in results if not x["ok"]]
        check("All nine files load", len(results) == 9 and not errors, "; ".join(errors))
        check_answers(http, "after the files")
        check_shared(url, env.get("SHARED_PASSWORD") or "")
        if not a.skip_webhooks:
            print("Sending about 3,800 webhooks one by one. This can take 15 minutes or more...", flush=True)
            out = subprocess.run([sys.executable, str(DATA / "webhook_emitter.py"), "--url", f"{url}/webhooks/payments",
                                  "--secret", env.get("WEBHOOK_SECRET") or "", "--seed", SEED],
                                 capture_output=True, text=True)
            # The single refused request is the forged one.
            check("Only the forged webhook is refused", "Non-2xx: 1. Still failing after retries: 0." in out.stdout,
                  (out.stdout or out.stderr).strip()[-300:])
            check("The forged payment was not saved",
                  http.get("/api/orders/pay_FORGED000000001/trail").status_code == 404)
            check_answers(http, "after the webhooks")
        r = http.post("/api/sync/razorpay", params={"month": "2026-12"})
        check("Razorpay test API answers", r.status_code == 200, r.text[:200])
    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()

"""Runs the supplied webhook_emitter.py twice against a throwaway local server and checks the result.

    python scripts/check_emitter.py
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent
EMITTER = ROOT / "02-pack/02-payment-reconciliation/data/webhook_emitter.py"
PORT = "8765"


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "check.db"
        env = os.environ | {"DATABASE_URL": f"sqlite:///{db.as_posix()}", "WEBHOOK_SECRET": "local-check",
                            "APP_PASSWORD": "local-check", "SESSION_SECRET": "local-check"}
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", PORT,
                                   "--log-level", "warning"], cwd=ROOT, env=env)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1)
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                sys.exit("Server did not start")
            for seed in ("7", "8"):
                subprocess.run([sys.executable, str(EMITTER), "--url",
                                f"http://127.0.0.1:{PORT}/webhooks/payments",
                                "--secret", "local-check", "--seed", seed], check=True)
                with sqlite3.connect(db) as c:
                    state = dict(c.execute("select status, count(*) from payments group by status"))
                    refunds = c.execute("select count(*) from refunds").fetchone()[0]
                    forged = c.execute("select count(*) from payments where payment_id like '%FORGED%'").fetchone()[0]
                c.close()
                print(f"seed {seed}: {state}, refunds {refunds}, forged {forged}", flush=True)
                assert (state, refunds, forged) == ({"captured": 3372, "failed": 199}, 48, 0)
        finally:
            server.terminate()
            server.wait()
    print("OK")


if __name__ == "__main__":
    main()

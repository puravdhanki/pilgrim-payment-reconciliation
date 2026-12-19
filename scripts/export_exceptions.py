"""Reconcile a folder of files without a server and write the exceptions.

    python scripts/export_exceptions.py <data folder> <YYYY-MM> [output file]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy.orm import Session  # noqa: E402

from app.db import make_engine  # noqa: E402
from app.ingest.service import ingest  # noqa: E402
from app.models import Base  # noqa: E402
from app.recon.engine import reconcile  # noqa: E402
from app.recon.service import load_dataset, rupees, to_csv  # noqa: E402


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    folder, month = Path(sys.argv[1]), sys.argv[2]
    out = Path(sys.argv[3] if len(sys.argv) > 3 else "output/exceptions.csv")
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        for f in sorted(folder.glob("*.csv")):
            print(f"{f.name}: {ingest(session, f.name, f.read_bytes()).inserted} rows")
        result = reconcile(load_dataset(session), month)
    out.parent.mkdir(exist_ok=True)
    out.write_text(to_csv(result.issues), encoding="utf-8", newline="\n")
    t = result.totals
    for name in ("expected", "received", "in_transit", "unlinked", "shortfalls", "excess", "difference"):
        print(f"{name:>12}: {rupees(getattr(t, name)):>14}")
    print(*result.notices, sep="\n")
    print(f"{len(result.issues)} exceptions written to {out}")


if __name__ == "__main__":
    main()

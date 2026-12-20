"""A database made by the first version keeps its data."""
from datetime import date

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db import create_tables, make_engine
from app.models import Base, Decision, ExceptionRow, Order, ReconRun


def old_database(engine):
    """The tables as the first version made them, with one row in each that changed."""
    number = "SERIAL" if engine.dialect.name == "postgresql" else "INTEGER"
    with engine.begin() as c:
        c.execute(text(f"""CREATE TABLE orders (id {number} PRIMARY KEY, order_id VARCHAR NOT NULL UNIQUE,
            created_at TIMESTAMP NOT NULL, customer_email VARCHAR NOT NULL, total BIGINT NOT NULL,
            payment_method VARCHAR NOT NULL, gateway VARCHAR NOT NULL, financial_status VARCHAR NOT NULL,
            delivery_status VARCHAR NOT NULL, delivered_at TIMESTAMP, tags VARCHAR NOT NULL)"""))
        c.execute(text(f"""CREATE TABLE resolutions (id {number} PRIMARY KEY, issue_type VARCHAR NOT NULL,
            order_id VARCHAR NOT NULL, payment_id VARCHAR NOT NULL, status VARCHAR NOT NULL, note TEXT NOT NULL,
            updated_at TIMESTAMP NOT NULL, UNIQUE (issue_type, order_id, payment_id))"""))
        # 31 October 19:00 UTC is already November in India
        c.execute(text("""INSERT INTO orders (order_id, created_at, customer_email, total, payment_method, gateway,
            financial_status, delivery_status, tags)
            VALUES ('PG1', '2026-10-31 19:00:00.000000', 'a@example.com', 100, 'cod', '', 'paid', 'delivered', '')"""))
        c.execute(text("""INSERT INTO resolutions (issue_type, order_id, payment_id, status, note, updated_at)
            VALUES ('REFUND_FAILED', 'PG1', 'p', 'resolved', 'Paid by UPI', '2026-12-01 10:00:00.000000')"""))
        tables = [Base.metadata.tables[n] for n in ("recon_runs", "exceptions")]
        Base.metadata.create_all(c, tables=tables)
    with Session(engine) as s:
        for _ in range(2):  # two runs found the same problem
            run = ReconRun(month="2026-11", as_of=date(2026, 12, 9), totals={}, notices=[], inputs="")
            s.add(run)
            s.flush()
            s.add(ExceptionRow(run_id=run.id, issue_type="REFUND_FAILED", order_id="PG1", payment_id="p", amount=1,
                               explanation=""))
        s.commit()


def check_upgrade(engine):
    old_database(engine)
    create_tables(engine)
    create_tables(engine)  # a second start changes nothing
    with Session(engine) as s:
        assert s.execute(select(Order.order_id, Order.month, Order.total)).all() == [("PG1", "2026-11", 100)]
        d = s.scalars(select(Decision)).one()
        assert (d.month, d.status, d.note, d.made_by) == ("2026-11", "resolved", "Paid by UPI", "Shared login")
        first = s.scalars(select(Order)).one()
        values = {c.name: getattr(first, c.name) for c in Order.__table__.columns if c.name != "id"}
        s.add(Order(**values | {"month": "2026-12"}))  # the ID alone is no longer unique
        s.commit()
        assert len(s.scalars(select(Order)).all()) == 2


def test_upgrade():
    check_upgrade(make_engine("sqlite://"))

"""Creates the tables, and brings a database made by an earlier version up to date.

Each step looks at what is there first, so running this again does nothing.
"""
from sqlalchemy import Connection, inspect, text

from app.models import Base, Order

INDIA_MONTH = {"postgresql": "to_char(created_at + interval '330 minutes', 'YYYY-MM')",
               "sqlite": "strftime('%Y-%m', created_at, '+330 minutes')"}


def add_order_month(c: Connection) -> None:
    """An order used to be known by its ID alone. Now it is the ID and the month."""
    month = INDIA_MONTH[c.dialect.name]
    if c.dialect.name == "sqlite":  # cannot drop a constraint, so copy into a new table
        kept = ", ".join(col["name"] for col in inspect(c).get_columns("orders"))
        c.execute(text("ALTER TABLE orders RENAME TO orders_old"))
        Order.__table__.create(c)
        c.execute(text(f"INSERT INTO orders ({kept}, month) SELECT {kept}, {month} FROM orders_old"))
        c.execute(text("DROP TABLE orders_old"))
        return
    old = [u["name"] for u in inspect(c).get_unique_constraints("orders") if u["column_names"] == ["order_id"]]
    c.execute(text("ALTER TABLE orders ADD COLUMN month VARCHAR"))
    c.execute(text(f"UPDATE orders SET month = {month}"))
    c.execute(text("ALTER TABLE orders ALTER COLUMN month SET NOT NULL"))
    for name in old:
        c.execute(text(f'ALTER TABLE orders DROP CONSTRAINT "{name}"'))
    c.execute(text("ALTER TABLE orders ADD CONSTRAINT orders_month_order_id_key UNIQUE (month, order_id)"))


def keep_old_resolutions(c: Connection) -> None:
    """Resolutions held only the latest note. Decisions keep every one, with who made it."""
    c.execute(text("""
        INSERT INTO decisions (month, issue_type, order_id, payment_id, status, note, made_by, made_at)
        SELECT found.month, r.issue_type, r.order_id, r.payment_id, r.status, r.note, 'Shared login', r.updated_at
        FROM resolutions r JOIN (
            SELECT DISTINCT runs.month, e.issue_type, e.order_id, e.payment_id
            FROM exceptions e JOIN recon_runs runs ON runs.id = e.run_id) found
        ON found.issue_type = r.issue_type AND found.order_id = r.order_id AND found.payment_id = r.payment_id"""))
    c.execute(text("DROP TABLE resolutions"))


def upgrade(c: Connection) -> None:
    look = inspect(c)
    tables = set(look.get_table_names())
    if "orders" in tables and "month" not in {col["name"] for col in look.get_columns("orders")}:
        add_order_month(c)
    Base.metadata.create_all(c)
    if "resolutions" in tables:
        keep_old_resolutions(c)

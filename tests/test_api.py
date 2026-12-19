import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import auth
from app.db import get_session, make_engine
from app.main import app
from app.models import Base
from tests.conftest import DATA, FILES

OUTPUT = DATA.parents[2] / "output/exceptions.csv"


@pytest.fixture(scope="module")
def env():
    mp = pytest.MonkeyPatch()
    mp.setenv("APP_PASSWORD", "test-password")
    mp.setenv("SESSION_SECRET", "test-session-secret")
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)

    def override():
        with Session(engine) as s:
            yield s
    app.dependency_overrides[get_session] = override
    auth.failures.clear()
    yield
    app.dependency_overrides.clear()
    engine.dispose()
    mp.undo()


@pytest.fixture(scope="module")
def client(env):
    c = TestClient(app)
    assert c.post("/login", data={"password": "test-password"}, follow_redirects=False).status_code == 303
    files = [("files", (f.name, f.read_bytes(), "text/csv")) for f in FILES]
    body = c.post("/api/uploads", files=files).json()
    assert all(r["ok"] for r in body["files"]) and len(body["files"]) == 9
    return c


@pytest.mark.parametrize("path", ["/api/summary?month=2026-11", "/api/exceptions?month=2026-11",
                                  "/api/exceptions.csv?month=2026-11", "/api/orders/PG1/trail", "/api/months"])
def test_api_needs_login(env, path):
    assert TestClient(app).get(path).status_code == 401


@pytest.mark.parametrize("path", ["/", "/exceptions", "/orders", "/upload"])
def test_pages_redirect_to_login(env, path):
    r = TestClient(app).get(path, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/login")


def test_health_is_public(env):
    assert TestClient(app).get("/health").status_code == 200


def test_wrong_password_and_forged_cookie(env):
    c = TestClient(app)
    assert c.post("/login", data={"password": "nope"}).status_code == 401
    c.cookies.set("session", "forged")
    assert c.get("/api/months").status_code == 401


def test_login_is_rate_limited(env):
    auth.failures.clear()
    c = TestClient(app)
    codes = [c.post("/login", data={"password": "nope"}).status_code for _ in range(12)]
    auth.failures.clear()
    assert codes[0] == 401 and codes[-1] == 429


def test_summary(client):
    s = client.get("/api/summary?month=2026-11").json()
    assert s["totals"]["expected"] == "5362149.86"
    assert s["totals"]["received"] == "5084720.13"
    assert s["totals"]["difference"] == "0.00"
    assert s["open_exceptions"] == 51


def test_csv_matches_committed_output(client):
    r = client.get("/api/exceptions.csv?month=2026-11")
    assert r.text == OUTPUT.read_text(encoding="utf-8")
    assert "exceptions" in r.headers["content-disposition"]


def test_filter_and_bad_month(client):
    assert len(client.get("/api/exceptions?month=2026-11&type=REFUND_FAILED").json()) == 4
    assert client.get("/api/summary?month=2026-13").status_code == 422


def test_resolution_survives_a_rerun(client):
    first = client.get("/api/exceptions?month=2026-11&type=REFUND_FAILED").json()[0]
    r = client.patch(f"/api/exceptions/{first['id']}", json={"status": "resolved", "note": "Paid by UPI"})
    assert r.status_code == 200
    assert client.post("/api/runs?month=2026-11").status_code == 200
    again = [e for e in client.get("/api/exceptions?month=2026-11").json()
             if e["payment_id"] == first["payment_id"] and e["issue_type"] == "REFUND_FAILED"][0]
    assert again["id"] != first["id"]
    assert (again["status"], again["note"]) == ("resolved", "Paid by UPI")
    assert client.patch("/api/exceptions/999999", json={"status": "open"}).status_code == 404
    assert client.patch(f"/api/exceptions/{again['id']}", json={"status": "bogus"}).status_code == 422


def test_trail_follows_the_money_to_the_bank(client):
    t = client.get("/api/orders/PG101344/trail").json()
    assert t["payments"][0]["payment_id"] == "1089658079"
    assert t["payments"][0]["bank"]["status"] == "received"
    assert client.get("/api/orders/pg101344/trail").status_code == 200      # any case
    assert client.get("/api/orders/1089658079/trail").json()["order"]["order_id"] == "PG101344"  # by payment
    assert client.get("/api/orders/NOPE/trail").status_code == 404


def test_one_bad_file_does_not_block_the_others(client):
    good = next(f for f in FILES if f.name == "refunds.csv")
    body = client.post("/api/uploads", files=[("files", ("x.csv", b"a,b\n1,2\n", "text/csv")),
                                              ("files", (good.name, good.read_bytes(), "text/csv"))]).json()
    assert [f["ok"] for f in body["files"]] == [False, True]
    assert "nine known files" in body["files"][0]["error"]


def test_oversized_upload_is_refused(client):
    big = b"x" * (4 * 1024 * 1024 + 1)
    body = client.post("/api/uploads", files=[("files", ("big.csv", big, "text/csv"))]).json()
    assert "4 MB" in body["files"][0]["error"]


@pytest.mark.parametrize("path", ["/", "/?month=2026-11", "/exceptions?month=2026-11",
                                  "/exceptions?month=2026-11&type=REFUND_FAILED", "/orders",
                                  "/orders?q=PG102291", "/orders?q=pay_5bvnNByBysqCRi", "/orders?q=nope", "/upload", "/guide",
                                  "/exceptions?month=2026-11&status=resolved"])
def test_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200 and "</html>" in r.text


def test_search_text_is_escaped(client):
    assert "<script>x" not in client.get("/orders", params={"q": "<script>x"}).text


# ---- a first-time visitor can follow it ----

def test_login_page_says_what_the_app_is_for(env):
    page = TestClient(app).get("/login").text
    for words in ("every rupee", "finance team", "Reviewer access", "made up"):
        assert words in page


def test_overview_gives_the_answer_in_words(client):
    page = client.get("/?month=2026-11").text
    assert "\u20b953,62,149.86" in page and "Deal with these first" in page
    assert "\u20b992,102.38" in page  # 1,05,351.68 missing less 13,249.30 that is not ours


def test_guide_covers_every_kind_of_problem(client):
    from html import escape

    from app.recon.catalog import CATALOG
    page = client.get("/guide").text
    assert all(escape(kind.label) in page for kind in CATALOG.values())


def test_upload_page_lists_all_nine_files(client):
    from app.ingest.parsers import FORMATS
    from app.pages import FILES as LISTED
    assert {f[0] for f in LISTED} == set(FORMATS)
    assert "Not loaded yet" not in client.get("/upload").text


def test_exceptions_filter_by_status(client):
    assert "Mark resolved" not in client.get("/exceptions?month=2026-11&status=resolved").text.split("<main>")[1] \
        .replace("Mark resolved when", "")
    assert client.get("/exceptions?month=2026-11&status=open").text.count("<article") >= 50


# ---- found in review ----

def test_rate_limit_holds_when_the_address_is_faked(env, monkeypatch):
    auth.failures.clear()
    monkeypatch.setattr(auth, "address_of", lambda request: str(len(auth.failures)))
    c = TestClient(app)
    codes = [c.post("/login", data={"password": "nope"}).status_code for _ in range(auth.MAX_FAILURES_OVERALL + 1)]
    auth.failures.clear()
    assert codes[-1] == 429


def test_event_saved_during_a_run_is_not_missed(client, monkeypatch):
    from sqlalchemy.orm import Session as S

    from app.models import WebhookEvent
    from app.recon import service
    engine = next(app.dependency_overrides[get_session]()).get_bind()
    real = service.load_dataset

    def load_then_event(session):
        ds = real(session)
        monkeypatch.setattr(service, "load_dataset", real)
        session.add(WebhookEvent(event_id="late", type="order.paid", payload={}))
        session.flush()
        return ds
    monkeypatch.setattr(service, "load_dataset", load_then_event)
    first = client.post("/api/runs?month=2026-11").json()["run_at"]
    assert client.get("/api/summary?month=2026-11").json()["run_at"] != first
    second = client.get("/api/summary?month=2026-11").json()["run_at"]
    assert client.get("/api/summary?month=2026-11").json()["run_at"] == second
    with S(engine) as s:
        s.delete(s.get(WebhookEvent, "late"))
        s.commit()


def test_clear_all_data_needs_the_typed_word(client):  # keep last: it empties the database
    assert client.post("/api/reset", json={"confirm": "yes"}).status_code == 422
    assert client.get("/api/months").json() == ["2026-11"]
    assert client.post("/api/reset", json={"confirm": "DELETE"}).status_code == 200
    assert client.get("/api/months").json() == []


def test_refused_orders_file_stops_the_rest_of_the_upload(client):
    head = ("order_id,created_at,customer_email,total,payment_method,gateway,financial_status,delivery_status,"
            "delivered_at,tags\n")
    row = "PG1,2026-{}-05T10:00:00+05:30,a@example.com,100,prepaid,razorpay,paid,delivered,,\n"
    refunds = next(f for f in FILES if f.name == "refunds.csv")
    client.post("/api/uploads", files=[("files", ("nov.csv", (head + row.format("11")).encode(), "text/csv"))])
    body = client.post("/api/uploads", files=[("files", ("refunds.csv", refunds.read_bytes(), "text/csv")),
                                              ("files", ("dec.csv", (head + row.format("12")).encode(), "text/csv"))]).json()
    assert [f["ok"] for f in body["files"]] == [False, False]

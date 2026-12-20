import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import auth
from app.accounts import ensure_server_accounts
from app.db import get_session, make_engine
from app.main import app
from app.models import Base
from app.recon.catalog import CATALOG
from tests.conftest import DATA, FILES

OUTPUT = DATA.parents[2] / "output/exceptions.csv"


@pytest.fixture(scope="module")
def env():
    mp = pytest.MonkeyPatch()
    mp.setenv("APP_PASSWORD", "test-password")
    mp.setenv("SESSION_SECRET", "test-session-secret")
    mp.setenv("SHARED_PASSWORD", "shared-password")
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        ensure_server_accounts(s)

    def override():
        with Session(engine) as s:
            yield s
    app.dependency_overrides[get_session] = override
    auth.failures.clear()
    yield
    app.dependency_overrides.clear()
    engine.dispose()
    mp.undo()


def login(username, password):
    c = TestClient(app)
    data = {"username": username, "password": password}
    assert c.post("/login", data=data, follow_redirects=False).status_code == 303
    return c


@pytest.fixture(scope="module")
def client(env):
    c = login("admin", "test-password")
    files = [("files", (f.name, f.read_bytes(), "text/csv")) for f in FILES]
    body = c.post("/api/uploads", files=files).json()
    assert all(r["ok"] for r in body["files"]) and len(body["files"]) == 9
    return c


@pytest.mark.parametrize("path", ["/api/summary?month=2026-11", "/api/exceptions?month=2026-11",
                                  "/api/exceptions.csv?month=2026-11", "/api/orders/PG1/trail", "/api/months"])
def test_api_needs_login(env, path):
    assert TestClient(app).get(path).status_code == 401


@pytest.mark.parametrize("path", ["/overview", "/exceptions", "/orders", "/upload"])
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


@pytest.mark.parametrize("note", ["", "    ", "ok", "klklkmmmmmm", "Refunded the second payment. Reference: "])
def test_a_problem_cannot_be_resolved_without_saying_what_was_done(client, note):
    e = client.get("/api/exceptions?month=2026-11&type=DUPLICATE_PAYMENT").json()[0]
    r = client.patch(f"/api/exceptions/{e['id']}", json={"status": "resolved", "note": note})
    assert r.status_code == 422 and r.json()["detail"].startswith(("Write", "Finish"))
    assert client.patch(f"/api/exceptions/{e['id']}", json={"status": "resolved"}).status_code == 422
    assert client.get("/api/exceptions?month=2026-11&type=DUPLICATE_PAYMENT").json()[0]["status"] == "open"


def test_every_problem_offers_a_start_for_the_note():
    assert all(kind.done for kind in CATALOG.values())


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


@pytest.mark.parametrize("path", ["/", "/overview", "/overview?month=2026-11", "/exceptions?month=2026-11",
                                  "/exceptions?month=2026-11&type=REFUND_FAILED", "/orders",
                                  "/orders?q=PG102291", "/orders?q=pay_5bvnNByBysqCRi", "/orders?q=nope", "/upload", "/guide",
                                  "/orders?by=email&q=example.com&page=3&problems=true", "/orders?start=2026-11-05&end=bad",
                                  "/exceptions?month=2026-11&status=resolved"])
def test_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200 and "</html>" in r.text


def test_search_text_is_escaped(client):
    assert "<script>x" not in client.get("/orders", params={"q": "<script>x"}).text


# ---- a first-time visitor can follow it ----

def test_login_page_says_what_the_app_is_for(env):
    page = TestClient(app).get("/login").text
    for words in ("every rupee", "finance team", "made up"):
        assert words in page


def test_overview_gives_the_answer_in_words(client):
    page = client.get("/overview?month=2026-11").text
    assert "\u20b953,62,149.86" in page and "Deal with these first" in page
    assert "\u20b992,102.38" in page  # 1,05,351.68 missing less 13,249.30 that is not ours


def test_landing_page_is_public_and_covers_every_kind_of_problem(env):
    from html import escape

    from app.recon.catalog import CATALOG
    page = TestClient(app).get("/").text
    assert all(escape(kind.label) in page for kind in CATALOG.values())


def test_upload_page_lists_all_nine_files(client):
    from app.ingest.parsers import FORMATS
    from app.pages import FILES as LISTED
    assert {f[0] for f in LISTED} == set(FORMATS)
    assert "Not loaded yet" not in client.get("/upload").text


def test_exceptions_filter_by_status(client):
    assert "data-resolve" not in client.get("/exceptions?month=2026-11&status=open&type=NOTHING").text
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


# ---- accounts and roles ----

@pytest.fixture(scope="module")
def viewer(client):
    new = {"username": "view@example.com", "name": "Vik", "role": "viewer", "password": "a-long-password"}
    assert client.post("/api/accounts", json=new).status_code == 201
    return login("view@example.com", "a-long-password")


def test_shared_login_is_on_the_page_and_opens_everything(client):
    page = TestClient(app).get("/login").text
    assert "finance@example.com" in page and "shared-password" in page
    shared = login("finance@example.com", "shared-password")
    for path in ("/overview", "/exceptions", "/orders?q=PG102291", "/upload", "/guide", "/activity"):
        assert shared.get(path).status_code == 200
    assert "data-resolve" in shared.get("/exceptions").text and "data-upload" in shared.get("/upload").text
    assert "data-reset" not in shared.get("/upload").text
    for method, path, body in ADMIN_ONLY:  # anyone can open this account, so it must not delete data
        assert shared.request(method, path, **body).status_code == 403


def test_login_page_is_plain_without_a_shared_password(env, monkeypatch):
    monkeypatch.setenv("SHARED_PASSWORD", "")
    assert "finance@example.com" not in TestClient(app).get("/login").text


def test_viewer_sees_no_buttons_that_change_things(viewer):
    page = viewer.get("/exceptions").text + viewer.get("/upload").text
    assert not any(form in page for form in ("data-resolve", "data-upload", "data-sync", "data-reset"))


CHANGES = [("post", "/api/uploads", {"files": [("files", ("x.csv", b"a", "text/csv"))]}),
           ("post", "/api/runs?month=2026-11", {}), ("post", "/api/sync/razorpay?month=2026-11", {}),
           ("patch", "/api/exceptions/1", {"json": {"status": "resolved"}})]
ADMIN_ONLY = [("post", "/api/reset", {"json": {"confirm": "DELETE"}}),
              ("post", "/api/accounts", {"json": {"username": "eve", "name": "Eve", "role": "admin", "password": "x" * 12}}),
              ("patch", "/api/accounts/1", {"json": {"role": "admin"}}),
              ("put", "/api/limits", {"json": {"gateway_days": 1, "cod_days": 1, "urgent_rupees": 1}})]


@pytest.mark.parametrize("method,path,body", CHANGES + ADMIN_ONLY)
def test_viewer_cannot_change_anything(viewer, method, path, body):
    r = viewer.request(method, path, **body)
    assert r.status_code == 403 and "viewer" in r.json()["detail"]


def test_every_api_change_needs_a_role():
    """A new route that forgets its role check fails here."""
    tested = {(m, p.split("?")[0]) for m, p, _ in CHANGES + ADMIN_ONLY}
    tested = {(m, "/".join("*" if part.isdigit() else part for part in p.split("/"))) for m, p in tested}
    import re
    paths = app.openapi()["paths"]
    found = {(m, re.sub(r"{\w+}", "*", p)) for p, methods in paths.items() for m in methods
             if m != "get" and p.startswith("/api")}
    assert found == tested


def test_finance_can_resolve_but_not_manage(client):
    r = client.post("/api/accounts", json={"username": "asha", "name": "Asha", "role": "finance", "password": "a-long-password"})
    assert r.status_code == 201
    asha = login("asha", "a-long-password")
    for method, path, body in ADMIN_ONLY:
        assert asha.request(method, path, **body).status_code == 403
    assert asha.get("/settings").status_code == 403 and client.get("/settings").status_code == 200
    e = asha.get("/api/exceptions?month=2026-11&type=AMOUNT_MISMATCH").json()[0]
    asha.patch(f"/api/exceptions/{e['id']}", json={"status": "resolved", "note": "Discount typed wrong"})
    client.patch(f"/api/exceptions/{e['id']}", json={"status": "open", "note": ""})
    e = next(x for x in asha.get("/api/exceptions?month=2026-11").json() if x["id"] == e["id"])
    assert e["status"] == "open"
    assert [(h["by"], h["status"]) for h in e["history"]] == [("Asha", "resolved"), ("Admin", "open")]
    assert "Discount typed wrong" in asha.get("/activity").text
    assert "Reopened by Admin" in client.get("/exceptions?month=2026-11").text


def test_turning_a_login_off_or_changing_its_password_ends_its_session(client):
    made = client.post("/api/accounts", json={"username": "ravi", "name": "Ravi", "role": "viewer", "password": "first-password"}).json()
    ravi = login("ravi", "first-password")
    assert ravi.get("/api/months").status_code == 200
    client.patch(f"/api/accounts/{made['id']}", json={"password": "second-password"})
    assert ravi.get("/api/months").status_code == 401
    ravi = login("ravi", "second-password")
    client.patch(f"/api/accounts/{made['id']}", json={"active": False})
    assert ravi.get("/api/months").status_code == 401
    assert TestClient(app).post("/login", data={"username": "ravi", "password": "second-password"}).status_code == 401


def test_account_rules(client):
    new = {"username": "meera", "name": "Meera", "role": "viewer", "password": "a-long-password"}
    assert client.post("/api/accounts", json=new | {"password": "short"}).status_code == 422
    assert client.post("/api/accounts", json=new | {"role": "owner"}).status_code == 422
    assert client.post("/api/accounts", json=new | {"username": "admin"}).status_code == 409
    assert client.patch("/api/accounts/1", json={"active": False}).status_code == 400  # set on the server


def test_changed_limits_are_used_at_once(client):
    before = client.get("/api/summary?month=2026-11").json()
    r = client.put("/api/limits", json={"gateway_days": 3, "cod_days": 60, "urgent_rupees": 5000})
    assert r.status_code == 200
    after = client.get("/api/summary?month=2026-11").json()
    assert after["exceptions"] == before["exceptions"] - 10  # the ten late COD parcels are within 60 days
    assert after["totals"]["difference"] == "0.00"
    client.put("/api/limits", json={"gateway_days": 3, "cod_days": 10, "urgent_rupees": 5000})
    assert client.get("/api/summary?month=2026-11").json()["totals"] == before["totals"]


def test_clear_all_data_needs_the_typed_word(client):  # keep last: it empties the database
    assert client.post("/api/reset", json={"confirm": "yes"}).status_code == 422
    assert client.get("/api/months").json() == ["2026-11"]
    assert client.post("/api/reset", json={"confirm": "DELETE"}).status_code == 200
    assert client.get("/api/months").json() == []
    assert client.get("/settings").status_code == 200  # logins survive


def test_same_order_id_in_two_months_shows_both(client):
    head = ("order_id,created_at,customer_email,total,payment_method,gateway,financial_status,delivery_status,"
            "delivered_at,tags\n")
    row = "PG1,2026-{}-05T10:00:00+05:30,a@example.com,{},prepaid,razorpay,paid,delivered,,\n"
    files = [("files", (m, (head + row.format(m, total)).encode(), "text/csv")) for m, total in (("11", 100), ("12", 250))]
    body = client.post("/api/uploads", files=files).json()
    assert [f["ok"] for f in body["files"]] == [True, True] and body["months"] == ["2026-12", "2026-11"]
    assert client.get("/api/orders/PG1/trail").json()["order"]["total"] == "250.00"
    assert client.get("/api/orders/PG1/trail?month=2026-11").json()["order"]["total"] == "100.00"
    assert "used in 2 months" in client.get("/orders?q=PG1").text

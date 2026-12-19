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
    big = b"x" * (10 * 1024 * 1024 + 1)
    body = client.post("/api/uploads", files=[("files", ("big.csv", big, "text/csv"))]).json()
    assert "10 MB" in body["files"][0]["error"]


@pytest.mark.parametrize("path", ["/", "/?month=2026-11", "/exceptions?month=2026-11",
                                  "/exceptions?month=2026-11&type=REFUND_FAILED", "/orders",
                                  "/orders?q=PG102291", "/orders?q=pay_5bvnNByBysqCRi", "/orders?q=nope", "/upload"])
def test_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200 and "</html>" in r.text


def test_search_text_is_escaped(client):
    assert "<script>x" not in client.get("/orders", params={"q": "<script>x"}).text

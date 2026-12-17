import sqlite3
from contextlib import closing
from datetime import date, timedelta
from html.parser import HTMLParser
from secrets import token_urlsafe
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from app import services
from app.main import create_app

TEST_DAY = date(2026, 1, 3)


class _CsrfInput(HTMLParser):
    def __init__(self):
        super().__init__()
        self.token = None

    def handle_starttag(self, tag, attrs):
        if tag == "input":
            attributes = dict(attrs)
            if attributes.get("name") == "csrf_token":
                self.token = attributes.get("value")


def form_token(client, path):
    response = client.get(path)
    assert response.status_code == 200
    parser = _CsrfInput()
    parser.feed(response.text)
    assert parser.token
    return parser.token


def submit_credentials(client, path, username, password):
    return client.post(
        path,
        data={
            "username": username,
            "password": password,
            "csrf_token": form_token(client, path),
        },
        follow_redirects=False,
    )


def register(client, username, password):
    response = submit_credentials(client, "/register", username, password)
    assert response.status_code == 303
    token_response = client.get("/api/csrf")
    assert token_response.status_code == 200
    client.headers["X-CSRF-Token"] = token_response.json()["csrf_token"]


def create_habit(client, title="Читать", goal="Прочитать 10 страниц"):
    response = client.post("/api/habits", json={"title": title, "goal": goal})
    assert response.status_code == 201
    habit = response.json()
    assert habit["title"] == title
    assert habit["goal"] == goal
    return habit


@pytest.fixture
def database_path(tmp_path):
    return tmp_path / "test.db"


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)
    monkeypatch.setattr(services, "today", lambda: TEST_DAY)


@pytest.fixture
def client(database_path):
    app = create_app(database_path=database_path, secret_key=token_urlsafe(32))
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def owner(client):
    register(client, "owner", token_urlsafe(16))
    return client


@pytest.fixture
def second_browser(client):
    with closing(TestClient(client.app)) as browser:
        yield browser


def test_create_habit(owner):
    habit = create_habit(owner)

    assert isinstance(habit["id"], int)
    assert habit["done_today"] is False
    assert habit["streak"] == 0
    assert habit["week_count"] == 0
    assert len(habit["week"]) == 7
    assert all(day["done"] is False for day in habit["week"])


def test_list_and_read_habit(owner):
    habit = create_habit(owner)

    listing = owner.get("/api/habits")
    assert listing.status_code == 200
    assert habit in listing.json()

    detail = owner.get(f"/api/habits/{habit['id']}")
    assert detail.status_code == 200
    assert detail.json() == habit


def test_patch_habit_preserves_unspecified_fields(owner):
    habit = create_habit(owner)
    path = f"/api/habits/{habit['id']}"

    response = owner.patch(path, json={"goal": "Прочитать 15 страниц"})
    assert response.status_code == 200
    expected = {**habit, "goal": "Прочитать 15 страниц"}
    assert response.json() == expected
    assert owner.get(path).json() == expected


def test_delete_habit_cascades_checkins(owner, database_path):
    habit_id = create_habit(owner)["id"]
    path = f"/api/habits/{habit_id}"
    assert owner.post(f"{path}/checkins").status_code == 201

    deleted = owner.delete(path)
    assert deleted.status_code == 204
    assert deleted.content == b""
    assert owner.get(path).status_code == 404

    with closing(sqlite3.connect(database_path)) as connection:
        count = connection.execute(
            "SELECT count(*) FROM checkins WHERE habit_id = ?", (habit_id,)
        ).fetchone()[0]
    assert count == 0


def test_missing_habit_returns_404(owner):
    path = "/api/habits/999999"

    assert owner.get(path).status_code == 404
    assert owner.patch(path, json={"title": "Прогулка"}).status_code == 404
    assert owner.delete(path).status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "   ", "goal": "Выйти на улицу"},
        {"title": "Прогулка"},
    ],
    ids=["blank-title", "missing-goal"],
)
def test_invalid_habit_returns_422(owner, payload):
    response = owner.post("/api/habits", json=payload)

    assert response.status_code == 422


def test_empty_patch_returns_422(owner):
    habit_id = create_habit(owner)["id"]

    assert owner.patch(f"/api/habits/{habit_id}", json={}).status_code == 422


@pytest.mark.parametrize(
    "day", ["2026-02-30", "2026-01-04"], ids=["invalid", "future"]
)
def test_invalid_checkin_date_returns_422(owner, day):
    habit_id = create_habit(owner)["id"]
    path = f"/api/habits/{habit_id}/checkins"

    response = owner.post(path, json={"date": day})
    assert response.status_code == 422
    assert owner.get(path).json() == []


def test_anonymous_api_returns_401(client):
    assert client.get("/api/csrf").status_code == 401
    assert client.get("/api/habits").status_code == 401

    response = client.post(
        "/api/habits", json={"title": "Прогулка", "goal": "Выйти на улицу"}
    )
    assert response.status_code == 401


def test_user_can_access_only_own_habits_and_checkins(owner, second_browser):
    habit = create_habit(owner)
    path = f"/api/habits/{habit['id']}"
    checkins_path = f"{path}/checkins"
    marked = owner.post(checkins_path)
    assert marked.status_code == 201
    checkin = marked.json()
    other_day = (TEST_DAY - timedelta(days=1)).isoformat()

    register(second_browser, "other_user", token_urlsafe(16))
    response = second_browser.get("/api/habits")
    assert response.status_code == 200
    assert habit["id"] not in {item["id"] for item in response.json()}
    assert second_browser.get(path).status_code == 404
    response = second_browser.patch(path, json={"title": "Прогулка"})
    assert response.status_code == 404
    assert second_browser.delete(path).status_code == 404
    assert second_browser.get(checkins_path).status_code == 404
    response = second_browser.post(checkins_path, json={"date": other_day})
    assert response.status_code == 404
    response = second_browser.delete(f"{checkins_path}/{checkin['date']}")
    assert response.status_code == 404

    assert owner.get(path).json()["title"] == habit["title"]
    assert owner.get(checkins_path).json() == [checkin]


def test_duplicate_username_returns_409(owner, second_browser):
    response = submit_credentials(
        second_browser, "/register", "OWNER", token_urlsafe(16)
    )

    assert response.status_code == 409
    assert "Это имя уже занято." in response.text
    assert second_browser.get("/api/habits").status_code == 401
    assert owner.get("/api/habits").status_code == 200


def test_login_and_logout(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert urlsplit(response.headers["Location"]).path == "/login"

    password = token_urlsafe(16)
    register(client, "owner", password)
    response = client.post(
        "/logout",
        data={"csrf_token": form_token(client, "/")},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert urlsplit(response.headers["Location"]).path == "/login"
    assert client.get("/api/habits").status_code == 401

    wrong_password = f"wrong-{password}"
    response = submit_credentials(client, "/login", "owner", wrong_password)
    assert response.status_code == 400
    assert "Неверное имя пользователя или пароль." in response.text
    assert client.get("/api/habits").status_code == 401

    response = submit_credentials(client, "/login", "owner", password)
    assert response.status_code == 303
    assert urlsplit(response.headers["Location"]).path == "/"
    assert client.get("/api/habits").status_code == 200


def test_authenticated_api_writes_require_csrf(owner):
    owner.headers.pop("X-CSRF-Token")
    payload = {"title": "Прогулка", "goal": "Выйти на улицу"}

    assert owner.post("/api/habits", json=payload).status_code == 403
    invalid_csrf = {"X-CSRF-Token": token_urlsafe(32)}
    response = owner.post("/api/habits", json=payload, headers=invalid_csrf)
    assert response.status_code == 403
    titles = {habit["title"] for habit in owner.get("/api/habits").json()}
    assert payload["title"] not in titles


def test_checkin_defaults_to_today_and_is_idempotent(owner):
    habit_id = create_habit(owner)["id"]
    path = f"/api/habits/{habit_id}/checkins"
    today = TEST_DAY.isoformat()
    expected = {"habit_id": habit_id, "date": today}

    first = owner.post(path)
    assert first.status_code == 201
    assert first.json() == expected
    repeat = owner.post(path, json={"date": today})
    assert repeat.status_code == 200
    assert repeat.json() == expected
    assert owner.get(path).json() == [expected]

    assert owner.delete(f"{path}/{today}").status_code == 204
    assert owner.get(path).json() == []
    assert owner.get(f"/api/habits/{habit_id}").json()["done_today"] is False


def test_streak_and_rolling_week(owner):
    habit_id = create_habit(owner)["id"]
    path = f"/api/habits/{habit_id}"
    first = owner.post(f"{path}/checkins")
    assert first.status_code == 201
    today = date.fromisoformat(first.json()["date"])

    for offset in (1, 3, 6, 7):
        day = (today - timedelta(days=offset)).isoformat()
        response = owner.post(f"{path}/checkins", json={"date": day})
        assert response.status_code == 201

    detail = owner.get(path)
    assert detail.status_code == 200
    habit = detail.json()
    assert habit["done_today"] is True
    assert habit["streak"] == 2
    assert habit["week_count"] == 4
    assert habit["week"] == [
        {
            "date": (today - timedelta(days=offset)).isoformat(),
            "done": offset in (6, 3, 1, 0),
        }
        for offset in range(6, -1, -1)
    ]


def test_habits_and_checkins_survive_app_restart(database_path):
    secret_key = token_urlsafe(32)
    password = token_urlsafe(16)
    app = create_app(database_path=database_path, secret_key=secret_key)
    with TestClient(app) as client:
        register(client, "owner", password)
        habit_id = create_habit(client)["id"]
        path = f"/api/habits/{habit_id}"
        response = client.post(f"{path}/checkins")
        assert response.status_code == 201
        checkin = response.json()
        habit = client.get(path).json()
        cookies = client.cookies

    restarted_app = create_app(
        database_path=database_path, secret_key=secret_key
    )
    with TestClient(restarted_app, cookies=cookies) as client:
        assert client.get(path).json() == habit
        client.cookies.clear()
        response = submit_credentials(client, "/login", "owner", password)
        assert response.status_code == 303
        assert client.get(path).json() == habit
        assert client.get(f"{path}/checkins").json() == [checkin]

    with closing(sqlite3.connect(database_path)) as connection:
        password_hash = connection.execute(
            "SELECT password_hash FROM users WHERE username = ?", ("owner",)
        ).fetchone()[0]
    assert password_hash
    assert password not in password_hash


def test_database_reset_signs_out_previous_session(database_path, tmp_path):
    secret_key = token_urlsafe(32)
    app = create_app(database_path=database_path, secret_key=secret_key)
    with TestClient(app) as browser:
        register(browser, "previous_user", token_urlsafe(16))
        previous_cookies = browser.cookies

    fresh_app = create_app(
        database_path=tmp_path / "reset.db", secret_key=secret_key
    )
    with TestClient(fresh_app) as browser:
        register(browser, "current_user", token_urlsafe(16))

    with TestClient(fresh_app, cookies=previous_cookies) as browser:
        assert browser.get("/api/habits").status_code == 401
        response = browser.get("/", follow_redirects=False)
        assert response.status_code == 303
        assert urlsplit(response.headers["Location"]).path == "/login"


def test_demo_habits_are_created_on_startup(database_path, monkeypatch):
    demo_password = token_urlsafe(16)
    monkeypatch.setenv("DEMO_PASSWORD", demo_password)
    app = create_app(database_path=database_path, secret_key=token_urlsafe(32))
    with TestClient(app) as client:
        response = submit_credentials(client, "/login", "demo", demo_password)
        assert response.status_code == 303
        habits = client.get("/api/habits")
        assert habits.status_code == 200
        assert len(habits.json()) == 3
        assert any(habit["week_count"] > 0 for habit in habits.json())

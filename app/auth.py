from secrets import compare_digest, token_urlsafe

from pwdlib import PasswordHash
from starlette.requests import Request

from . import db, services

DEMO_USERNAME = "demo"
password_hasher = PasswordHash.recommended()


def dummy_password_hash():
    return password_hasher.hash(token_urlsafe(32))


def register_user(connection, credentials):
    """Сохраняет хеш пароля и добавляет примеры новому пользователю."""
    password_hash = password_hasher.hash(credentials.password)
    user_id = db.add_user(connection, credentials.username, password_hash)
    if user_id is not None:
        services.add_demo_habits(connection, user_id)
    return user_id


def authenticate(connection, credentials, dummy_hash):
    """Проверяет пароль, используя запасной хеш для неизвестного имени."""
    user = db.find_user(connection, credentials.username)
    password_hash = user["password_hash"] if user else dummy_hash
    password_matches = password_hasher.verify(
        credentials.password, password_hash
    )
    return user if password_matches else None


def start_session(request: Request, user_id: int, username: str):
    """Начинает новую сессию и привязывает ее к текущей базе."""
    request.session.clear()
    request.session.update(
        user_id=user_id,
        username=username,
        database_id=request.app.state.database_id,
        csrf_token=token_urlsafe(32),
    )


def get_csrf_token(request: Request):
    """Возвращает токен сессии и создает его при первом обращении."""
    if "csrf_token" not in request.session:
        request.session["csrf_token"] = token_urlsafe(32)
    return request.session["csrf_token"]


def valid_csrf(request: Request, submitted: str | None):
    """Проверяет токен формы или API по токену текущей сессии."""
    expected = request.session.get("csrf_token")
    return bool(
        expected
        and submitted
        and submitted.isascii()
        and compare_digest(expected, submitted)
    )

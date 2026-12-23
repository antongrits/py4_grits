import sqlite3
from contextlib import contextmanager
from pathlib import Path
from secrets import token_urlsafe

from .models import SCHEMA


@contextmanager
def connect(database_path: Path):
    """Открывает соединение SQLite с проверкой внешних ключей."""
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            yield connection
    finally:
        connection.close()


def initialize(database_path: Path):
    """Создает таблицы и возвращает постоянный идентификатор базы."""
    with connect(database_path) as connection:
        connection.executescript(SCHEMA)
        connection.execute(
            "INSERT INTO database_identity (id, value) VALUES (1, ?) "
            "ON CONFLICT(id) DO NOTHING",
            (token_urlsafe(32),),
        )
        return connection.execute(
            "SELECT value FROM database_identity WHERE id = 1"
        ).fetchone()["value"]


def add_user(connection, username, password_hash):
    """Возвращает ID нового пользователя или None, если имя занято."""
    cursor = connection.execute(
        "INSERT INTO users (username, password_hash) VALUES (?, ?) "
        "ON CONFLICT(username) DO NOTHING",
        (username, password_hash),
    )
    return cursor.lastrowid if cursor.rowcount else None


def find_user(connection, username):
    return connection.execute(
        "SELECT id, username, password_hash FROM users WHERE username = ?",
        (username,),
    ).fetchone()


def habit_rows(connection, user_id, habit_id=None):
    """Выбирает привычки владельца с отметками, включая пустые."""
    return connection.execute(
        """
        SELECT habits.id, habits.title, habits.goal, checkins.date
        FROM habits
        LEFT JOIN checkins ON checkins.habit_id = habits.id
        WHERE habits.user_id = ? AND (? IS NULL OR habits.id = ?)
        ORDER BY habits.id DESC, checkins.date
        """,
        (user_id, habit_id, habit_id),
    ).fetchall()


def add_habit(connection, user_id, title, goal):
    cursor = connection.execute(
        "INSERT INTO habits (user_id, title, goal) VALUES (?, ?, ?)",
        (user_id, title, goal),
    )
    return cursor.lastrowid


def change_habit(connection, user_id, habit_id, title=None, goal=None):
    """Обновляет переданные поля только у привычки владельца."""
    cursor = connection.execute(
        """
        UPDATE habits SET title = coalesce(?, title), goal = coalesce(?, goal)
        WHERE id = ? AND user_id = ?
        """,
        (title, goal, habit_id, user_id),
    )
    return bool(cursor.rowcount)


def remove_habit(connection, user_id, habit_id):
    cursor = connection.execute(
        "DELETE FROM habits WHERE id = ? AND user_id = ?", (habit_id, user_id)
    )
    return bool(cursor.rowcount)


def owns_habit(connection, user_id, habit_id):
    owner = connection.execute(
        "SELECT 1 FROM habits WHERE id = ? AND user_id = ?",
        (habit_id, user_id),
    ).fetchone()
    return owner is not None


def mark_day(connection, user_id, habit_id, day):
    """Добавляет отметку владельца, если такой даты еще нет."""
    cursor = connection.execute(
        """
        INSERT INTO checkins (habit_id, date)
        SELECT id, ? FROM habits WHERE id = ? AND user_id = ?
        ON CONFLICT(habit_id, date) DO NOTHING
        """,
        (day.isoformat(), habit_id, user_id),
    )
    return bool(cursor.rowcount)


def unmark_day(connection, user_id, habit_id, day):
    """Убирает отметку за день только у привычки владельца."""
    connection.execute(
        """
        DELETE FROM checkins
        WHERE date = ? AND habit_id IN (
            SELECT id FROM habits WHERE id = ? AND user_id = ?
        )
        """,
        (day.isoformat(), habit_id, user_id),
    )

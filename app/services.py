from datetime import date, datetime, timedelta
from itertools import groupby
from zoneinfo import ZoneInfo

from . import db
from .schemas import CheckinRead, HabitRead, WeekDay

ONE_DAY = timedelta(days=1)
MINSK = ZoneInfo("Europe/Minsk")
DEMO_HABITS = (
    ("Читать каждый день", "Прочитать 10 страниц книги.", (1, 2, 3)),
    ("Гулять пешком", "Пройтись 20 минут в удобном темпе.", (0, 1, 3, 5)),
    ("Делать разминку", "Выделить 5 минут на упражнения.", (2, 4)),
)


class HabitNotFound(Exception):
    pass


def today():
    return datetime.now(MINSK).date()


def current_streak(marked_days, day):
    """Считает серию от последней отметки сегодня или вчера."""
    if day not in marked_days:
        day -= ONE_DAY
    streak = 0
    while day in marked_days:
        streak += 1
        day -= ONE_DAY
    return streak


def habit_summary(row, marked_days, day):
    """Собирает данные привычки и статистику за последние семь дней."""
    week_dates = [day - offset * ONE_DAY for offset in range(6, -1, -1)]
    week = [
        WeekDay(date=week_day, done=week_day in marked_days)
        for week_day in week_dates
    ]
    return HabitRead(
        id=row["id"],
        title=row["title"],
        goal=row["goal"],
        done_today=day in marked_days,
        streak=current_streak(marked_days, day),
        week_count=sum(entry.done for entry in week),
        week=week,
    )


def list_habits(connection, user_id, day):
    """Группирует строки SQLite по привычкам и рассчитывает сводки."""
    rows = db.habit_rows(connection, user_id)
    habits = []
    for _, group in groupby(rows, key=lambda row: row["id"]):
        entries = list(group)
        habits.append(habit_summary(entries[0], marked_dates(entries), day))
    return habits


def filter_habits(habits, query):
    """Ищет совпадения в названии и цели без учета регистра."""
    term = query.strip().casefold()
    return [
        habit
        for habit in habits
        if term in habit.title.casefold() or term in habit.goal.casefold()
    ]


def marked_dates(rows):
    """Собирает множество дат, пропуская строки без отметки."""
    return {
        date.fromisoformat(row["date"])
        for row in rows
        if row["date"] is not None
    }


def get_habit(connection, user_id, habit_id, day):
    rows = checkin_rows(connection, user_id, habit_id)
    return habit_summary(rows[0], marked_dates(rows), day)


def checkin_rows(connection, user_id, habit_id):
    """Загружает строки привычки владельца или сообщает об отсутствии."""
    rows = db.habit_rows(connection, user_id, habit_id)
    if not rows:
        raise HabitNotFound
    return rows


def list_checkins(connection, user_id, habit_id):
    """Возвращает фактические отметки привычки в порядке дат."""
    return [
        CheckinRead(habit_id=habit_id, date=date.fromisoformat(row["date"]))
        for row in checkin_rows(connection, user_id, habit_id)
        if row["date"] is not None
    ]


def update_habit(connection, user_id, habit_id, changes, day):
    """Меняет поля привычки и возвращает пересчитанную сводку."""
    if not db.change_habit(connection, user_id, habit_id, **changes):
        raise HabitNotFound
    return get_habit(connection, user_id, habit_id, day)


def delete_habit(connection, user_id, habit_id):
    if not db.remove_habit(connection, user_id, habit_id):
        raise HabitNotFound


def mark_habit(connection, user_id, habit_id, day):
    """Различает повторную отметку и недоступную привычку."""
    added = db.mark_day(connection, user_id, habit_id, day)
    if not added and not db.owns_habit(connection, user_id, habit_id):
        raise HabitNotFound
    return added


def unmark_habit(connection, user_id, habit_id, day):
    """Снимает отметку или сообщает, что привычка недоступна."""
    db.unmark_day(connection, user_id, habit_id, day)
    if not db.owns_habit(connection, user_id, habit_id):
        raise HabitNotFound


def add_demo_habits(connection, user_id):
    """Заполняет новый аккаунт примерами и недавними отметками."""
    day = today()
    for title, goal, offsets in DEMO_HABITS:
        habit_id = db.add_habit(connection, user_id, title, goal)
        for offset in offsets:
            db.mark_day(connection, user_id, habit_id, day - offset * ONE_DAY)

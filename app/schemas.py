from datetime import date as CalendarDate
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    StringConstraints,
    model_validator,
)

Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Goal = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]
Username = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, pattern=r"^[A-Za-z0-9_-]{3,32}$"
    ),
]
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]


def parse_iso_date(value):
    """Принимает дату строго в формате ГГГГ-ММ-ДД."""
    if isinstance(value, str):
        parsed = CalendarDate.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    raise ValueError("Введите дату в формате ГГГГ-ММ-ДД.")


IsoDate = Annotated[CalendarDate, BeforeValidator(parse_iso_date)]


class Credentials(BaseModel):
    username: Username
    password: Password


class HabitCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title
    goal: Goal


class HabitUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    goal: Goal | None = None

    @model_validator(mode="after")
    def validate_changes(self):
        """Отклоняет пустое обновление и явно переданные None."""
        changes = self.model_dump(exclude_unset=True)
        if not changes or None in changes.values():
            raise ValueError("Укажите название, цель или оба поля.")
        return self


class CheckinCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: IsoDate | None = None


class CheckinRead(BaseModel):
    habit_id: int
    date: CalendarDate


class WeekDay(BaseModel):
    date: CalendarDate
    done: bool


class HabitRead(BaseModel):
    id: int
    title: str
    goal: str
    done_today: bool
    streak: int
    week_count: int
    week: list[WeekDay]


class CsrfToken(BaseModel):
    csrf_token: str

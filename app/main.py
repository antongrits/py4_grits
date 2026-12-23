import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException
from fastapi import Path as PathParameter
from fastapi import Request, Response, Security
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from starlette.middleware.sessions import SessionMiddleware

from . import auth, db, services
from .schemas import (
    CheckinCreate,
    CheckinRead,
    Credentials,
    CsrfToken,
    HabitCreate,
    HabitRead,
    HabitUpdate,
    IsoDate,
)

APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=APP_DIR / "templates")
web = APIRouter(include_in_schema=False)
api = APIRouter(
    prefix="/api", responses={401: {"description": "Требуется вход."}}
)
HabitId = Annotated[int, PathParameter(ge=1, le=2**63 - 1)]


def render(request, name, status_code=200, **context):
    """Передает в шаблон контекст страницы и данные текущей сессии."""
    return templates.TemplateResponse(
        request=request,
        name=name,
        context={
            "username": request.session.get("username"),
            "csrf_token": auth.get_csrf_token(request),
            **context,
        },
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


def redirect(request, route, **params):
    path = request.url_for(route, **params).path
    return RedirectResponse(path, status_code=303)


def require_web_user(request: Request):
    """Возвращает ID вошедшего пользователя или ведет на форму входа."""
    user_id = request.session.get("user_id")
    if user_id is None:
        location = request.url_for("login_page").path
        raise HTTPException(303, headers={"Location": location})
    return user_id


def require_api_csrf(
    request: Request,
    token: Annotated[
        str | None,
        Security(APIKeyHeader(
            name="X-CSRF-Token",
            description=(
                "Войдите на сайте и скопируйте токен из GET /api/csrf."
            ),
            auto_error=False,
        )),
    ],
):
    if not auth.valid_csrf(request, token):
        raise HTTPException(403, "Требуется действующий токен CSRF.")


def require_form_csrf(
    request: Request, csrf_token: Annotated[str, Form()] = ""
):
    if not auth.valid_csrf(request, csrf_token):
        raise HTTPException(
            403, "Форма устарела. Обновите страницу и повторите действие."
        )


WebUser = Annotated[int, Depends(require_web_user)]
FormValue = Annotated[str, Form()]
FORM_CSRF = [Depends(require_form_csrf)]
WEB_CSRF = [Depends(require_web_user), Depends(require_form_csrf)]
API_CSRF = [Depends(require_api_csrf)]


def credentials_form(
    request, template, username_value="", error=None, status_code=200
):
    return render(
        request,
        template,
        status_code=status_code,
        username_value=username_value,
        error=error,
    )


@web.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if request.session.get("user_id") is not None:
        return redirect(request, "dashboard")
    return credentials_form(request, "login.html")


@web.post("/login", dependencies=FORM_CSRF)
def login(
    request: Request, username: FormValue = "", password: FormValue = ""
):
    """Проверяет учетные данные и открывает сессию либо показывает ошибку."""
    user = None
    try:
        credentials = Credentials(username=username, password=password)
    except ValidationError:
        credentials = None
    if credentials is not None:
        with db.connect(request.app.state.database_path) as connection:
            user = auth.authenticate(
                connection, credentials, request.app.state.dummy_hash
            )
    if user is None:
        return credentials_form(
            request,
            "login.html",
            username,
            "Неверное имя пользователя или пароль.",
            400,
        )
    auth.start_session(request, user["id"], user["username"])
    return redirect(request, "dashboard")


@web.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    if request.session.get("user_id") is not None:
        return redirect(request, "dashboard")
    return credentials_form(request, "register.html")


@web.post("/register", dependencies=FORM_CSRF)
def register(
    request: Request, username: FormValue = "", password: FormValue = ""
):
    """Создает аккаунт и открывает сессию после успешной регистрации."""
    try:
        credentials = Credentials(username=username, password=password)
    except ValidationError:
        return credentials_form(
            request,
            "register.html",
            username,
            "Имя должно содержать 3–32 латинские буквы, цифры, "
            "дефисы или подчёркивания. "
            "Пароль должен содержать 8–128 символов.",
            400,
        )

    user_id = None
    if credentials.username != auth.DEMO_USERNAME:
        with db.connect(request.app.state.database_path) as connection:
            user_id = auth.register_user(connection, credentials)
    if user_id is None:
        return credentials_form(
            request, "register.html", username, "Это имя уже занято.", 409
        )
    auth.start_session(request, user_id, credentials.username)
    return redirect(request, "dashboard")


@web.post("/logout", dependencies=WEB_CSRF)
def logout(request: Request):
    request.session.clear()
    return redirect(request, "login_page")


@web.get("/", response_class=HTMLResponse)
def dashboard(request: Request, user_id: WebUser, q: str = ""):
    """Показывает результаты поиска и сводку по всем привычкам."""
    day = services.today()
    with db.connect(request.app.state.database_path) as connection:
        habits = services.list_habits(connection, user_id, day)
    return render(
        request,
        "dashboard.html",
        habits=services.filter_habits(habits, q),
        q=q,
        today=day,
        total_habits=len(habits),
        completed_today=sum(habit.done_today for habit in habits),
        best_streak=max((habit.streak for habit in habits), default=0),
    )


def habit_form(request, habit=None, values=None, errors=None, status_code=200):
    """Заполняет форму данными привычки или повторно показывает ввод."""
    if values is None:
        values = (
            {"title": habit.title, "goal": habit.goal}
            if habit
            else {"title": "", "goal": ""}
        )
    return render(
        request,
        "habit_form.html",
        status_code=status_code,
        habit=habit,
        values=values,
        errors=errors or {},
        is_edit=habit is not None,
    )


def validate_habit_form(values):
    """Возвращает проверенные данные или ошибки отдельных полей."""
    try:
        return HabitCreate.model_validate(values), {}
    except ValidationError as error:
        messages = {
            "title": "Введите название длиной от 1 до 100 символов.",
            "goal": "Введите цель длиной от 1 до 300 символов.",
        }
        fields = [issue["loc"][0] for issue in error.errors()]
        return None, {field: messages[field] for field in fields}


@web.get("/habits/new", response_class=HTMLResponse)
def new_habit(request: Request, user_id: WebUser):
    return habit_form(request)


@web.post("/habits", dependencies=WEB_CSRF)
def create_habit(
    request: Request,
    user_id: WebUser,
    title: FormValue = "",
    goal: FormValue = "",
):
    """Сохраняет привычку из формы или показывает ошибки ввода."""
    values = {"title": title, "goal": goal}
    payload, errors = validate_habit_form(values)
    if errors:
        return habit_form(
            request, values=values, errors=errors, status_code=422
        )
    with db.connect(request.app.state.database_path) as connection:
        db.add_habit(connection, user_id, payload.title, payload.goal)
    return redirect(request, "dashboard")


@web.get("/habits/{habit_id:int}", response_class=HTMLResponse)
def habit_detail(request: Request, user_id: WebUser, habit_id: HabitId):
    day = services.today()
    with db.connect(request.app.state.database_path) as connection:
        habit = services.get_habit(connection, user_id, habit_id, day)
    return render(request, "habit_detail.html", habit=habit, today=day)


@web.get("/habits/{habit_id:int}/edit", response_class=HTMLResponse)
def edit_habit(request: Request, user_id: WebUser, habit_id: HabitId):
    with db.connect(request.app.state.database_path) as connection:
        habit = services.get_habit(
            connection, user_id, habit_id, services.today()
        )
    return habit_form(request, habit)


@web.post("/habits/{habit_id:int}/edit", dependencies=WEB_CSRF)
def update_habit(
    request: Request,
    user_id: WebUser,
    habit_id: HabitId,
    title: FormValue = "",
    goal: FormValue = "",
):
    """Сохраняет правки и оставляет введенные значения при ошибке."""
    day = services.today()
    values = {"title": title, "goal": goal}
    payload, errors = validate_habit_form(values)
    with db.connect(request.app.state.database_path) as connection:
        if errors:
            habit = services.get_habit(connection, user_id, habit_id, day)
            return habit_form(request, habit, values, errors, status_code=422)
        services.update_habit(
            connection, user_id, habit_id, payload.model_dump(), day
        )
    return redirect(request, "habit_detail", habit_id=habit_id)


@web.post("/habits/{habit_id:int}/delete", dependencies=WEB_CSRF)
def delete_habit(request: Request, user_id: WebUser, habit_id: HabitId):
    with db.connect(request.app.state.database_path) as connection:
        services.delete_habit(connection, user_id, habit_id)
    return redirect(request, "dashboard")


@web.post("/habits/{habit_id:int}/check", dependencies=WEB_CSRF)
def check_habit(request: Request, user_id: WebUser, habit_id: HabitId):
    with db.connect(request.app.state.database_path) as connection:
        services.mark_habit(connection, user_id, habit_id, services.today())
    return redirect(request, "dashboard")


@web.post("/habits/{habit_id:int}/uncheck", dependencies=WEB_CSRF)
def uncheck_habit(request: Request, user_id: WebUser, habit_id: HabitId):
    with db.connect(request.app.state.database_path) as connection:
        services.unmark_habit(connection, user_id, habit_id, services.today())
    return redirect(request, "dashboard")


@api.get("/csrf", response_model=CsrfToken, summary="Получить токен CSRF")
def api_csrf(request: Request):
    return CsrfToken(csrf_token=auth.get_csrf_token(request))


@api.get(
    "/habits",
    response_model=list[HabitRead],
    summary="Получить список привычек",
)
def api_list_habits(request: Request, q: str = ""):
    user_id = request.session["user_id"]
    with db.connect(request.app.state.database_path) as connection:
        habits = services.list_habits(connection, user_id, services.today())
    return services.filter_habits(habits, q)


@api.post(
    "/habits",
    response_model=HabitRead,
    status_code=201,
    dependencies=API_CSRF,
    summary="Создать привычку",
)
def api_create_habit(
    request: Request, response: Response, payload: HabitCreate
):
    """Создает привычку и возвращает ее адрес в заголовке Location."""
    user_id = request.session["user_id"]
    with db.connect(request.app.state.database_path) as connection:
        habit_id = db.add_habit(
            connection, user_id, payload.title, payload.goal
        )
        habit = services.get_habit(
            connection, user_id, habit_id, services.today()
        )
    detail_url = request.url_for("api_get_habit", habit_id=habit_id)
    response.headers["Location"] = detail_url.path
    return habit


@api.get(
    "/habits/{habit_id}", response_model=HabitRead, summary="Получить привычку"
)
def api_get_habit(request: Request, habit_id: HabitId):
    user_id = request.session["user_id"]
    with db.connect(request.app.state.database_path) as connection:
        return services.get_habit(
            connection, user_id, habit_id, services.today()
        )


@api.patch(
    "/habits/{habit_id}",
    response_model=HabitRead,
    dependencies=API_CSRF,
    summary="Изменить привычку",
)
def api_update_habit(
    request: Request, habit_id: HabitId, payload: HabitUpdate
):
    """Меняет только поля, переданные в запросе."""
    with db.connect(request.app.state.database_path) as connection:
        return services.update_habit(
            connection,
            request.session["user_id"],
            habit_id,
            payload.model_dump(exclude_unset=True),
            services.today(),
        )


@api.delete(
    "/habits/{habit_id}",
    status_code=204,
    dependencies=API_CSRF,
    summary="Удалить привычку",
)
def api_delete_habit(request: Request, habit_id: HabitId):
    with db.connect(request.app.state.database_path) as connection:
        services.delete_habit(connection, request.session["user_id"], habit_id)
    return Response(status_code=204)


@api.get(
    "/habits/{habit_id}/checkins",
    response_model=list[CheckinRead],
    summary="Получить отметки привычки",
)
def api_checkins(request: Request, habit_id: HabitId):
    with db.connect(request.app.state.database_path) as connection:
        return services.list_checkins(
            connection, request.session["user_id"], habit_id
        )


@api.post(
    "/habits/{habit_id}/checkins",
    response_model=CheckinRead,
    status_code=201,
    responses={
        200: {
            "model": CheckinRead,
            "description": "Отметка за этот день уже есть.",
        }
    },
    dependencies=API_CSRF,
    summary="Поставить отметку за день",
)
def api_mark_day(
    request: Request,
    response: Response,
    habit_id: HabitId,
    payload: CheckinCreate | None = None,
):
    """Ставит отметку на выбранную дату и различает повторный запрос."""
    today = services.today()
    day = payload.date if payload and payload.date else today
    if day > today:
        raise HTTPException(422, "Отметка за будущий день недоступна.")
    user_id = request.session["user_id"]
    with db.connect(request.app.state.database_path) as connection:
        added = services.mark_habit(connection, user_id, habit_id, day)
    if not added:
        response.status_code = 200
    return CheckinRead(habit_id=habit_id, date=day)


@api.delete(
    "/habits/{habit_id}/checkins/{checkin_date}",
    status_code=204,
    dependencies=API_CSRF,
    summary="Снять отметку за день",
)
def api_unmark_day(request: Request, habit_id: HabitId, checkin_date: IsoDate):
    user_id = request.session["user_id"]
    with db.connect(request.app.state.database_path) as connection:
        services.unmark_habit(connection, user_id, habit_id, checkin_date)
    return Response(status_code=204)


def is_api_request(request):
    """Распознает пути API с учетом префикса приложения."""
    path = request.scope["path"]
    root = request.scope.get("root_path", "")
    if root and path.startswith(root + "/"):
        path = path[len(root):]
    return path == "/api" or path.startswith("/api/")


async def protect_api(request, call_next):
    """Проверяет готовность базы и сессию перед доступом к API."""
    database_id = request.app.state.database_id
    if database_id is None:
        return JSONResponse(
            {"detail": "Сервис ещё запускается."}, status_code=503
        )
    session_database = request.session.get("database_id")
    if request.session.get("user_id") and session_database != database_id:
        request.session.clear()

    api_request = is_api_request(request)
    if api_request and not request.session.get("user_id"):
        response = JSONResponse(
            {"detail": "Требуется вход в аккаунт."}, status_code=401
        )
    else:
        response = await call_next(request)
    if api_request:
        response.headers["Cache-Control"] = "no-store"
    return response


async def habit_not_found(request, error):
    """Возвращает ошибку в виде HTML для сайта и JSON для API."""
    if is_api_request(request):
        return JSONResponse(
            {"detail": "Привычка не найдена."}, status_code=404
        )
    return render(request, "404.html", status_code=404)


async def http_error(request, error):
    """Формирует перенаправления и ответы об ошибках для сайта и API."""
    if error.status_code == 403 and not is_api_request(request):
        return PlainTextResponse(
            error.detail,
            status_code=403,
            headers={"Cache-Control": "no-store"},
        )
    if error.status_code == 303:
        return Response(status_code=303, headers=error.headers)
    return JSONResponse(
        {"detail": error.detail},
        status_code=error.status_code,
        headers=error.headers,
    )


def create_app(
    database_path: str | Path | None = None, secret_key: str | None = None
):
    """Настраивает приложение с указанной базой и ключом сессии."""
    if database_path is None:
        database_path = (
            os.environ.get("DATABASE_PATH") or APP_DIR.parent / "ritm.db"
        )
    if secret_key is None:
        secret_key = os.environ.get("SESSION_SECRET")
    secure = (
        os.environ.get("SESSION_COOKIE_SECURE") == "1"
        or os.environ.get("RENDER") == "true"
    )

    @asynccontextmanager
    async def lifespan(application):
        """Готовит базу и создает демо-аккаунт, если задан пароль."""
        if not secret_key or len(secret_key.strip()) < 32:
            raise RuntimeError(
                "Укажите SESSION_SECRET длиной не менее 32 символов."
            )
        demo_password = os.environ.get("DEMO_PASSWORD")
        demo_credentials = None
        if demo_password:
            try:
                demo_credentials = Credentials(
                    username=auth.DEMO_USERNAME, password=demo_password
                )
            except ValidationError:
                raise RuntimeError(
                    "Пароль DEMO_PASSWORD должен содержать 8–128 символов."
                ) from None
        database_id = db.initialize(application.state.database_path)
        application.state.dummy_hash = auth.dummy_password_hash()
        if demo_credentials is not None:
            with db.connect(application.state.database_path) as connection:
                if db.find_user(connection, auth.DEMO_USERNAME) is None:
                    auth.register_user(connection, demo_credentials)
        application.state.database_id = database_id
        try:
            yield
        finally:
            application.state.database_id = None

    application = FastAPI(title="Ритм", version="1.0.0", lifespan=lifespan)
    application.state.database_path = Path(database_path).expanduser()
    application.state.database_id = None
    application.middleware("http")(protect_api)
    if secret_key:
        application.add_middleware(
            SessionMiddleware,
            secret_key=secret_key,
            session_cookie="ritm_session",
            max_age=7 * 24 * 60 * 60,
            same_site="lax",
            https_only=secure,
        )
    application.add_exception_handler(services.HabitNotFound, habit_not_found)
    application.add_exception_handler(HTTPException, http_error)
    application.include_router(web)
    application.include_router(api)
    application.mount(
        "/static",
        StaticFiles(directory=APP_DIR / "static", check_dir=False),
        name="static",
    )

    @application.get("/healthz", include_in_schema=False)
    def health():
        return {"status": "ok"}

    return application


app = create_app()

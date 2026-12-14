import re
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
import psycopg2
from psycopg2.extras import RealDictCursor

import i18n

app = FastAPI()

# Папка templates рядом с main.py (работает, откуда бы ни запускали сервер)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

# Настройки подключения к PostgreSQL — в db_config.py (берутся из .env, пароль не хранится в коде)
from db_config import DB_CONFIG


# ---------------------------------------------------------------------------
# Язык сайта: en / ru / kk. Хранится в cookie "lang", по умолчанию английский.
# ---------------------------------------------------------------------------
def get_lang(request: Request) -> str:
    lang = request.cookies.get("lang", i18n.DEFAULT)
    return lang if lang in i18n.LANGS else i18n.DEFAULT


@app.get("/lang/{code}")
def set_lang(code: str, next: str = "/"):
    if not next.startswith("/") or next.startswith("//"):
        next = "/"
    response = RedirectResponse(next, status_code=303)
    if code in i18n.LANGS:
        response.set_cookie("lang", code, max_age=60 * 60 * 24 * 365, samesite="lax")
    return response


# Переводы данных лежат в колонках *_en и *_kk (их создаёт migrate_i18n.py).
# Пока скрипт не запускали, сайт показывает данные как есть (по-русски).
I18N_DB = {"ready": False}


def L(column: str, lang: str, has_kk: bool = True) -> str:
    """SQL-выражение для колонки на нужном языке: s.service_name → COALESCE(s.service_name_en, s.service_name)"""
    if lang == "ru" or not I18N_DB["ready"] or (lang == "kk" and not has_kk):
        return column
    return f"COALESCE({column}_{lang}, {column})"


# ---------------------------------------------------------------------------
# Фильтры для шаблонов (учитывают язык страницы)
# ---------------------------------------------------------------------------
@pass_context
def fmt_date(ctx, value):
    """1990-05-15 → 15 May 1990 / 15 мая 1990 / 1990 жылғы 15 мамыр"""
    if isinstance(value, (date, datetime)):
        return i18n.format_date(value, ctx.get("lang", i18n.DEFAULT))
    return value or "—"


@pass_context
def fmt_month(ctx, value, short=False):
    return i18n.month_name(value.month, ctx.get("lang", i18n.DEFAULT), short=short)


@pass_context
def fmt_fee(ctx, value):
    """0 → Free / Бесплатно / Тегін, 1500 → 1 500 ₸"""
    if value is None or Decimal(value) == 0:
        return i18n.translate("Free", ctx.get("lang", i18n.DEFAULT))
    return f"{Decimal(value):,.0f} ₸".replace(",", " ")


# Статусы из CHECK-ограничений таблиц application и document
STATUS_LABELS = {
    "pending": "Pending",
    "in_progress": "In progress",
    "approved": "Approved",
    "rejected": "Rejected",
    "completed": "Completed",
    "draft": "Draft",
    "issued": "Issued",
    "expired": "Expired",
    "cancelled": "Cancelled",
}


@pass_context
def status_label(ctx, value):
    label = STATUS_LABELS.get(value, (value or "—").replace("_", " ").capitalize())
    return i18n.translate(label, ctx.get("lang", i18n.DEFAULT))


def app_ref(application_id: int) -> str:
    """Номер заявки для людей: 94 → APP-000094"""
    return f"APP-{application_id:06d}"


def parse_app_ref(value: str):
    """APP-000094, app 94, 000094, 94 → 94. Если цифр нет — None."""
    digits = re.findall(r"\d+", value or "")
    return int(digits[-1]) if digits else None


templates.env.filters.update(fmt_date=fmt_date, fmt_month=fmt_month, fmt_fee=fmt_fee,
                             status_label=status_label, app_ref=app_ref)


# ---------------------------------------------------------------------------
# Типы учреждений (CHECK в таблице institution) → категории услуг на сайте
# Порядок здесь = порядок на главной. Названия переводятся через i18n.py
# ---------------------------------------------------------------------------
CATEGORY_NAMES = {
    "tson": "Public Service Centres (TsON)",
    "hospital": "Healthcare",
    "school": "Education",
    "police": "Police",
    "court": "Courts",
    "ministry_office": "Ministry offices",
    "other": "Other services",
}

# Какие переходы статуса разрешены сотруднику (соответствует CHECK в таблице application)
STATUS_FLOW = {
    "pending":     ["in_progress", "rejected"],
    "in_progress": ["approved", "rejected"],
    "approved":    ["completed"],
    "completed":   [],
    "rejected":    [],
}
STATUS_ACTIONS = {
    "in_progress": "Start processing",
    "approved":    "Approve",
    "rejected":    "Reject",
    "completed":   "Mark as completed",
}
STATUS_STEPS = ["pending", "in_progress", "approved", "completed"]


# ---------------------------------------------------------------------------
# Подключение к базе
# ---------------------------------------------------------------------------
class DatabaseError(Exception):
    """База недоступна или SQL-запрос упал."""


@contextmanager
def db_cursor():
    """Открывает соединение, отдаёт курсор, делает commit и закрывает соединение.
    Любая ошибка PostgreSQL превращается в DatabaseError (подробности — в терминале)."""
    try:
        conn = psycopg2.connect(**DB_CONFIG)
    except psycopg2.OperationalError as e:
        print(f"[DB] Не удалось подключиться: {e}")
        raise DatabaseError()
    try:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cursor:
            if not I18N_DB["ready"]:
                cursor.execute("""SELECT 1 FROM information_schema.columns
                                  WHERE table_name = 'service' AND column_name = 'service_name_en'""")
                I18N_DB["ready"] = cursor.fetchone() is not None
            yield cursor
    except psycopg2.Error as e:
        print(f"[DB] Ошибка SQL: {e}")
        raise DatabaseError()
    finally:
        conn.close()


def render(request: Request, template: str, status_code: int = 200, **context):
    lang = get_lang(request)
    path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    if request.method != "GET":       # после отправки формы язык меняем на той же странице без повторной отправки
        path = request.headers.get("referer", "/").split(str(request.base_url).rstrip("/"), 1)[-1] or "/"
    return templates.TemplateResponse(template, {
        "request": request,
        "lang": lang,
        "langs": i18n.LANG_LABELS,
        "_": i18n.translator(lang),
        "lang_next": quote(path, safe="/?=&"),
        **context,
    }, status_code=status_code)


def db_unavailable(request: Request, active: str = None):
    return render(request, "db_error.html", status_code=503, active=active)


def valid_iin(value: str) -> bool:
    return value.isdigit() and len(value) == 12


# ---------------------------------------------------------------------------
# Главная и выписка по ИИН
# ---------------------------------------------------------------------------
def load_categories(cur, lang):
    """Категории = типы учреждений, у которых есть услуги. Для карточки — число услуг и 3 примера."""
    name = L("s.service_name", lang)
    cur.execute(f"""
        SELECT COALESCE(i.type, 'other') AS type,
               COUNT(*)                  AS services,
               (ARRAY_AGG({name} ORDER BY {name}))[1:3] AS examples
        FROM service s
        LEFT JOIN institution i ON i.institution_id = s.institution_id
        GROUP BY 1
    """)
    rows = {r["type"]: r for r in cur.fetchall()}
    order = list(CATEGORY_NAMES) + sorted(set(rows) - set(CATEGORY_NAMES))
    return [
        {"type": t, "name": CATEGORY_NAMES.get(t, t.replace("_", " ").capitalize()),
         "services": rows[t]["services"], "examples": rows[t]["examples"]}
        for t in order if t in rows
    ]


def load_totals(cur):
    """Короткая сводка по базе для главной и дашборда."""
    cur.execute("""
        SELECT (SELECT COUNT(*) FROM citizen)     AS citizens,
               (SELECT COUNT(*) FROM application) AS applications,
               (SELECT COUNT(*) FROM service)     AS services,
               (SELECT COUNT(*) FROM institution) AS institutions,
               (SELECT COUNT(*) FROM official)    AS officials,
               (SELECT COUNT(*) FROM document)    AS documents,
               (SELECT COUNT(*) FROM ministry)    AS ministries,
               (SELECT COUNT(*) FROM application WHERE status IN ('pending', 'in_progress')) AS open_applications
    """)
    return cur.fetchone()


def load_monthly(cur, months: int):
    """Заявки по месяцам за последние N месяцев (месяцы без заявок тоже показываются)."""
    cur.execute("""
        SELECT m::date AS month, COUNT(a.application_id) AS n
        FROM generate_series(DATE_TRUNC('month', CURRENT_DATE) - (%s - 1) * INTERVAL '1 month',
                             DATE_TRUNC('month', CURRENT_DATE), INTERVAL '1 month') AS m
        LEFT JOIN application a ON DATE_TRUNC('month', a.application_date) = m
        GROUP BY m ORDER BY m
    """, (months,))
    return cur.fetchall()


DB_DOWN = "The registry is temporarily unavailable: no connection to the database. See the terminal for details."


def show_home(request: Request, error: str = None, inn: str = None, missing_inn: str = None):
    lang = get_lang(request)
    categories, totals, recent, monthly = [], None, [], []
    try:
        with db_cursor() as cur:
            categories = load_categories(cur, lang)
            totals = load_totals(cur)
            monthly = load_monthly(cur, 12)
            cur.execute(f"""
                SELECT a.application_id, a.application_date, a.status,
                       {L('s.service_name', lang)} AS service_name, {L('i.city', lang)} AS city
                FROM application a
                JOIN service s          ON s.service_id = a.service_id
                LEFT JOIN institution i ON i.institution_id = s.institution_id
                ORDER BY a.application_date DESC, a.application_id DESC
                LIMIT 3
            """)
            recent = cur.fetchall()
    except DatabaseError:
        error = error or DB_DOWN
    return render(request, "index.html", error=error, inn=inn, missing_inn=missing_inn,
                  categories=categories, totals=totals, recent=recent, monthly=monthly, active="search")


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return show_home(request)


@app.post("/search", response_class=HTMLResponse)
def search(request: Request, inn: str = Form(...)):
    return extract_response(request, inn)


def extract_response(request: Request, inn: str):
    """Выписка по ИИН. Используется формой поиска (POST /search) и ссылками (GET /citizens/{iin})."""
    lang = get_lang(request)
    inn = inn.strip()
    if not valid_iin(inn):
        return show_home(request, "The IIN must contain exactly 12 digits, with no spaces or letters.", inn)

    try:
        with db_cursor() as cur:
            cur.execute(f"""
                SELECT c.*, {L('c.full_name', lang, has_kk=False)} AS full_name, {L('c.address', lang)} AS address
                FROM citizen c WHERE c.iin = %s
            """, (inn,))
            citizen = cur.fetchone()
            if citizen:
                cid = citizen["citizen_id"]
                cur.execute("""
                    SELECT phone_number, is_primary FROM citizen_phone
                    WHERE citizen_id = %s ORDER BY is_primary DESC, phone_id
                """, (cid,))
                phones = cur.fetchall()

                cur.execute(f"""
                    SELECT a.application_id, a.application_date, a.status, a.priority, a.comment,
                           {L('s.service_name', lang)} AS service_name,
                           {L('i.name', lang)} AS institution, {L('i.city', lang)} AS city
                    FROM application a
                    JOIN service s          ON s.service_id = a.service_id
                    LEFT JOIN institution i ON i.institution_id = s.institution_id
                    WHERE a.citizen_id = %s
                    ORDER BY a.application_date DESC, a.application_id DESC
                """, (cid,))
                applications = cur.fetchall()

                cur.execute(f"""
                    SELECT d.document_id, {L('d.document_type', lang)} AS document_type, d.document_number,
                           d.issue_date, d.expiry_date, d.status,
                           {L('o.full_name', lang, has_kk=False)} AS official, {L('o.position', lang)} AS position
                    FROM document d
                    JOIN application a   ON a.application_id = d.application_id
                    LEFT JOIN official o ON o.official_id = d.processed_by
                    WHERE a.citizen_id = %s
                    ORDER BY d.issue_date DESC NULLS LAST, d.document_id DESC
                """, (cid,))
                documents = cur.fetchall()
    except DatabaseError:
        return show_home(request, DB_DOWN, inn)

    if citizen is None:
        return show_home(request, "No citizen with this IIN was found in the registry. Check the digits and try again.",
                         inn, missing_inn=inn)

    generated_at = datetime.now()
    return render(
        request, "profile.html",
        citizen=citizen, phones=phones, applications=applications, documents=documents,
        generated_at=generated_at,
        extract_number=f"USR-{generated_at:%Y%m%d}-{inn[-4:]}-{generated_at:%H%M%S}",
        active="search",
    )


# ---------------------------------------------------------------------------
# Услуги по категориям
# ---------------------------------------------------------------------------
@app.get("/services/{type}", response_class=HTMLResponse)
def category_page(request: Request, type: str, city: str = ""):
    lang = get_lang(request)
    try:
        with db_cursor() as cur:
            cur.execute(f"""
                SELECT s.service_id, {L('s.service_name', lang)} AS service_name,
                       {L('s.service_type', lang)} AS service_type, s.fee,
                       {L('s.description', lang)} AS description,
                       i.institution_id, {L('i.name', lang)} AS institution, {L('i.city', lang)} AS city
                FROM service s
                LEFT JOIN institution i ON i.institution_id = s.institution_id
                WHERE COALESCE(i.type, 'other') = %s
                ORDER BY 2, 8
            """, (type,))
            services = cur.fetchall()
    except DatabaseError:
        return db_unavailable(request, "services")

    if not services:
        return RedirectResponse("/#services", status_code=303)

    cities = sorted({s["city"] for s in services if s["city"]})
    shown = [s for s in services if not city or s["city"] == city]
    return render(
        request, "category.html",
        type=type, name=CATEGORY_NAMES.get(type, type.replace("_", " ").capitalize()),
        services=shown, total=len(services), cities=cities, city=city, active="services",
    )


# ---------------------------------------------------------------------------
# Заявка на услугу → таблица application
# ---------------------------------------------------------------------------
def load_service(cur, service_id: int, lang: str):
    cur.execute(f"""
        SELECT s.service_id, s.fee,
               {L('s.service_name', lang)} AS service_name, {L('s.description', lang)} AS description,
               {L('s.service_type', lang)} AS service_type,
               {L('i.name', lang)} AS institution, {L('i.city', lang)} AS city,
               {L('i.address', lang)} AS address, i.phone AS institution_phone,
               COALESCE(i.type, 'other') AS category
        FROM service s
        LEFT JOIN institution i ON i.institution_id = s.institution_id
        WHERE s.service_id = %s
    """, (service_id,))
    return cur.fetchone()


def show_apply(request: Request, service, form=None, errors=None, status_code=200):
    return render(
        request, "apply.html", status_code=status_code,
        service=service, category_name=CATEGORY_NAMES.get(service["category"], "Services"),
        form=form or {}, errors=errors or {}, active="services",
    )


@app.get("/apply/{service_id}", response_class=HTMLResponse)
def apply_form(request: Request, service_id: int):
    try:
        with db_cursor() as cur:
            service = load_service(cur, service_id, get_lang(request))
    except DatabaseError:
        return db_unavailable(request, "services")
    if service is None:
        return RedirectResponse("/#services", status_code=303)
    return show_apply(request, service)


@app.post("/apply/{service_id}", response_class=HTMLResponse)
def apply_submit(request: Request, service_id: int, iin: str = Form(""), comment: str = Form("")):
    lang = get_lang(request)
    form = {"iin": iin.strip(), "comment": comment.strip()}
    errors = {}
    try:
        with db_cursor() as cur:
            service = load_service(cur, service_id, lang)
            if service is None:
                return RedirectResponse("/#services", status_code=303)

            if not valid_iin(form["iin"]):
                errors["iin"] = "Enter your IIN: exactly 12 digits, with no spaces or letters."
            if len(form["comment"]) > 500:
                errors["comment"] = "The comment must be 500 characters or fewer."

            citizen = None
            if not errors:
                cur.execute(f"""SELECT citizen_id, iin, {L('full_name', lang, has_kk=False)} AS full_name
                                FROM citizen WHERE iin = %s""", (form["iin"],))
                citizen = cur.fetchone()
                if citizen is None:
                    errors["iin"] = "No citizen with this IIN was found in the registry. Check the digits."

            if not errors:
                cur.execute("""
                    INSERT INTO application (citizen_id, service_id, comment)
                    VALUES (%s, %s, %s)
                    RETURNING *
                """, (citizen["citizen_id"], service_id, form["comment"] or None))
                application = cur.fetchone()
    except DatabaseError:
        return db_unavailable(request, "services")

    if errors:
        return show_apply(request, service, form, errors, status_code=422)

    return render(
        request, "apply_done.html",
        application=application, citizen=citizen, service=service,
        reference=app_ref(application["application_id"]),
        active="services",
    )


# ---------------------------------------------------------------------------
# Справочник: министерства → учреждения → сотрудники и услуги
# ---------------------------------------------------------------------------
@app.get("/directory", response_class=HTMLResponse)
def directory(request: Request, q: str = ""):
    lang = get_lang(request)
    q = q.strip()
    name, minister = L("m.name", lang), L("m.minister_name", lang, has_kk=False)
    try:
        with db_cursor() as cur:
            cur.execute(f"""
                SELECT m.ministry_id, {name} AS name, {minister} AS minister_name, m.established_year,
                       COUNT(i.institution_id) AS institutions
                FROM ministry m
                LEFT JOIN institution i ON i.ministry_id = m.ministry_id
                WHERE %s = '' OR m.name ILIKE %s OR m.minister_name ILIKE %s
                      OR {name} ILIKE %s OR {minister} ILIKE %s
                GROUP BY m.ministry_id
                ORDER BY COUNT(i.institution_id) DESC, 2
            """, (q, f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%"))
            ministries = cur.fetchall()
            cur.execute("SELECT COUNT(*) AS n FROM ministry")
            total = cur.fetchone()["n"]
    except DatabaseError:
        return db_unavailable(request, "directory")
    return render(request, "directory.html", ministries=ministries, total=total, q=q, active="directory")


@app.get("/directory/ministry/{ministry_id}", response_class=HTMLResponse)
def ministry_page(request: Request, ministry_id: int):
    lang = get_lang(request)
    try:
        with db_cursor() as cur:
            cur.execute(f"""
                SELECT m.ministry_id, m.established_year, {L('m.name', lang)} AS name,
                       {L('m.minister_name', lang, has_kk=False)} AS minister_name
                FROM ministry m WHERE m.ministry_id = %s
            """, (ministry_id,))
            ministry = cur.fetchone()
            if ministry:
                cur.execute(f"""
                    SELECT i.institution_id, i.type, {L('i.name', lang)} AS name, {L('i.city', lang)} AS city,
                           {L('i.address', lang)} AS address,
                           COUNT(DISTINCT o.official_id) AS officials, COUNT(DISTINCT s.service_id) AS services
                    FROM institution i
                    LEFT JOIN official o ON o.institution_id = i.institution_id
                    LEFT JOIN service s  ON s.institution_id = i.institution_id
                    WHERE i.ministry_id = %s
                    GROUP BY i.institution_id
                    ORDER BY 4, 3
                """, (ministry_id,))
                institutions = cur.fetchall()
    except DatabaseError:
        return db_unavailable(request, "directory")
    if ministry is None:
        return RedirectResponse("/directory", status_code=303)
    return render(request, "ministry.html", ministry=ministry, institutions=institutions,
                  category_names=CATEGORY_NAMES, active="directory")


@app.get("/directory/institution/{institution_id}", response_class=HTMLResponse)
def institution_page(request: Request, institution_id: int):
    lang = get_lang(request)
    try:
        with db_cursor() as cur:
            cur.execute(f"""
                SELECT i.institution_id, i.type, i.phone, i.ministry_id,
                       {L('i.name', lang)} AS name, {L('i.city', lang)} AS city, {L('i.address', lang)} AS address,
                       {L('m.name', lang)} AS ministry
                FROM institution i
                LEFT JOIN ministry m ON m.ministry_id = i.ministry_id
                WHERE i.institution_id = %s
            """, (institution_id,))
            institution = cur.fetchone()
            if institution:
                cur.execute(f"""
                    SELECT o.official_id, o.phone, o.email,
                           {L('o.full_name', lang, has_kk=False)} AS full_name, {L('o.position', lang)} AS position
                    FROM official o WHERE o.institution_id = %s ORDER BY 4
                """, (institution_id,))
                officials = cur.fetchall()
                cur.execute(f"""
                    SELECT s.service_id, s.fee, {L('s.service_name', lang)} AS service_name,
                           {L('s.description', lang)} AS description
                    FROM service s WHERE s.institution_id = %s ORDER BY 3
                """, (institution_id,))
                services = cur.fetchall()
    except DatabaseError:
        return db_unavailable(request, "directory")
    if institution is None:
        return RedirectResponse("/directory", status_code=303)
    return render(request, "institution.html", institution=institution, officials=officials,
                  services=services, category_names=CATEGORY_NAMES, active="directory")


# ---------------------------------------------------------------------------
# Добавление гражданина → таблицы citizen и citizen_phone
# ---------------------------------------------------------------------------
def show_citizen_form(request: Request, form=None, errors=None, status_code=200):
    return render(request, "citizen_new.html", status_code=status_code,
                  form=form or {}, errors=errors or {}, today=date.today().isoformat(), active="services")


@app.get("/citizens/new", response_class=HTMLResponse)
def citizen_new_form(request: Request, inn: str = ""):
    # ?inn=... подставляет ИИН (ссылка с главной, когда гражданин не найден)
    return show_citizen_form(request, {"iin": inn.strip()} if inn.strip().isdigit() else None)


@app.post("/citizens/new", response_class=HTMLResponse)
def citizen_new_submit(
    request: Request,
    iin: str = Form(""),
    full_name: str = Form(""),
    birth_date: str = Form(""),
    gender: str = Form(""),
    address: str = Form(""),
    email: str = Form(""),
    phone: str = Form(""),
):
    form = {
        "iin": iin.strip(),
        "full_name": " ".join(full_name.split()),
        "birth_date": birth_date.strip(),
        "gender": gender,
        "address": " ".join(address.split()),
        "email": email.strip().lower(),
        "phone": phone.strip(),
    }
    errors = {}

    if not valid_iin(form["iin"]):
        errors["iin"] = "Enter the IIN: exactly 12 digits, with no spaces or letters."
    if len(form["full_name"]) < 3:
        errors["full_name"] = "Enter the citizen’s full name."

    birth = None
    try:
        birth = date.fromisoformat(form["birth_date"])
    except ValueError:
        errors["birth_date"] = "Enter the date of birth."
    if birth and not (date(1900, 1, 1) <= birth <= date.today()):
        errors["birth_date"] = "The date of birth must be in the past and after 1 January 1900."

    if form["gender"] not in ("M", "F"):
        errors["gender"] = "Select the gender."

    if form["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", form["email"]):
        errors["email"] = "Enter an email address in the correct format, like name@example.kz."

    phone_clean = None
    if form["phone"]:
        digits = re.sub(r"[\s()-]", "", form["phone"])
        if not re.fullmatch(r"\+?\d{10,15}", digits):
            errors["phone"] = "Enter the phone number in international format, for example +77011234567."
        else:
            phone_clean = digits if digits.startswith("+") else "+" + digits

    if errors:
        return show_citizen_form(request, form, errors, status_code=422)

    citizen = None
    try:
        with db_cursor() as cur:
            cur.execute("SELECT 1 FROM citizen WHERE iin = %s", (form["iin"],))
            if cur.fetchone():
                errors["iin"] = "A citizen with this IIN is already in the registry."
            else:
                cur.execute("""
                    INSERT INTO citizen (iin, full_name, birth_date, gender, address, email)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING *
                """, (form["iin"], form["full_name"], birth, form["gender"],
                      form["address"] or None, form["email"] or None))
                citizen = cur.fetchone()
                if phone_clean:
                    cur.execute("""
                        INSERT INTO citizen_phone (citizen_id, phone_number, is_primary)
                        VALUES (%s, %s, TRUE)
                    """, (citizen["citizen_id"], phone_clean))
    except DatabaseError:
        errors["form"] = "The citizen was not saved: no connection to the database. See the terminal for details."

    if errors:
        return show_citizen_form(request, form, errors, status_code=422)

    return render(request, "citizen_done.html", citizen=citizen, phone=phone_clean, active="services")


# ---------------------------------------------------------------------------
# Отслеживание заявки (для граждан): номер заявки + ИИН
# ---------------------------------------------------------------------------
def load_application(cur, application_id: int, lang: str):
    cur.execute(f"""
        SELECT a.*, c.iin, c.email, {L('c.full_name', lang, has_kk=False)} AS full_name,
               {L('s.service_name', lang)} AS service_name, s.fee, {L('s.service_type', lang)} AS service_type,
               i.institution_id, {L('i.name', lang)} AS institution, {L('i.city', lang)} AS city,
               COALESCE(i.type, 'other') AS category
        FROM application a
        JOIN citizen c          ON c.citizen_id = a.citizen_id
        JOIN service s          ON s.service_id = a.service_id
        LEFT JOIN institution i ON i.institution_id = s.institution_id
        WHERE a.application_id = %s
    """, (application_id,))
    return cur.fetchone()


def load_document(cur, application_id: int, lang: str):
    cur.execute(f"""
        SELECT d.document_id, d.document_number, d.issue_date, d.expiry_date, d.status,
               {L('d.document_type', lang)} AS document_type,
               {L('o.full_name', lang, has_kk=False)} AS official, {L('o.position', lang)} AS position
        FROM document d
        LEFT JOIN official o ON o.official_id = d.processed_by
        WHERE d.application_id = %s
    """, (application_id,))
    return cur.fetchone()


@app.get("/track", response_class=HTMLResponse)
def track(request: Request, ref: str = "", iin: str = ""):
    lang = get_lang(request)
    form = {"ref": ref.strip(), "iin": iin.strip()}
    errors, application, document = {}, None, None

    if form["ref"] or form["iin"]:          # форма отправлена
        app_id = parse_app_ref(form["ref"])
        if app_id is None:
            errors["ref"] = "Enter the application number, for example APP-000018."
        if not valid_iin(form["iin"]):
            errors["iin"] = "Enter the applicant’s IIN: exactly 12 digits."
        if not errors:
            try:
                with db_cursor() as cur:
                    application = load_application(cur, app_id, lang)
                    # Показываем заявку только если ИИН совпадает — чужие заявки не видны
                    if application is None or application["iin"] != form["iin"]:
                        application = None
                        errors["form"] = "No application matches this number and IIN. Check both and try again."
                    else:
                        document = load_document(cur, app_id, lang)
            except DatabaseError:
                return db_unavailable(request, "track")

    return render(request, "track.html", status_code=422 if errors else 200,
                  form=form, errors=errors, application=application, document=document,
                  steps=STATUS_STEPS, active="track")


# ---------------------------------------------------------------------------
# Рабочее место сотрудника: заявки
# ---------------------------------------------------------------------------
PAGE_SIZE = 25


@app.get("/workspace", response_class=HTMLResponse)
def workspace(request: Request, status: str = "", category: str = "", q: str = "", page: int = 1):
    lang = get_lang(request)
    q = q.strip()
    page = max(page, 1)
    where, params = [], []
    if status in STATUS_LABELS:
        where.append("a.status = %s"); params.append(status)
    if category:
        where.append("COALESCE(i.type, 'other') = %s"); params.append(category)
    if q:
        ref_id = parse_app_ref(q) if q.upper().startswith("APP") else None
        if ref_id:
            where.append("a.application_id = %s"); params.append(ref_id)
        else:
            where.append(f"(c.full_name ILIKE %s OR {L('c.full_name', lang, has_kk=False)} ILIKE %s OR c.iin LIKE %s "
                         f"OR s.service_name ILIKE %s OR {L('s.service_name', lang)} ILIKE %s)")
            params += [f"%{q}%", f"%{q}%", f"{q}%", f"%{q}%", f"%{q}%"]
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    base_sql = f"""
        FROM application a
        JOIN citizen c          ON c.citizen_id = a.citizen_id
        JOIN service s          ON s.service_id = a.service_id
        LEFT JOIN institution i ON i.institution_id = s.institution_id
        {where_sql}
    """
    try:
        with db_cursor() as cur:
            cur.execute(f"SELECT COUNT(*) AS n {base_sql}", params)
            total = cur.fetchone()["n"]
            cur.execute(f"""
                SELECT a.application_id, a.application_date, a.status, a.priority, c.iin,
                       {L('c.full_name', lang, has_kk=False)} AS full_name,
                       {L('s.service_name', lang)} AS service_name,
                       {L('i.name', lang)} AS institution, {L('i.city', lang)} AS city
                {base_sql}
                ORDER BY a.application_date DESC, a.application_id DESC
                LIMIT %s OFFSET %s
            """, params + [PAGE_SIZE, (page - 1) * PAGE_SIZE])
            rows = cur.fetchall()
            cur.execute("SELECT status, COUNT(*) AS n FROM application GROUP BY status")
            counts = {r["status"]: r["n"] for r in cur.fetchall()}
            categories = load_categories(cur, lang)
    except DatabaseError:
        return db_unavailable(request, "workspace")

    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    return render(request, "workspace.html", rows=rows, total=total, page=min(page, pages), pages=pages,
                  status=status, category=category, q=q, counts=counts, categories=categories,
                  status_labels=STATUS_LABELS, active="workspace")


def show_application(request: Request, application_id: int, notice: str = None, errors: dict = None, form: dict = None):
    lang = get_lang(request)
    try:
        with db_cursor() as cur:
            application = load_application(cur, application_id, lang)
            if application is None:
                return RedirectResponse("/workspace", status_code=303)
            document = load_document(cur, application_id, lang)
            # Сотрудники учреждения, которое оказывает услугу (для выдачи документа)
            cur.execute(f"""
                SELECT official_id, {L('full_name', lang, has_kk=False)} AS full_name, {L('position', lang)} AS position
                FROM official WHERE institution_id = %s ORDER BY 2
            """, (application["institution_id"],))
            officials = cur.fetchall()
    except DatabaseError:
        return db_unavailable(request, "workspace")

    next_statuses = STATUS_FLOW.get(application["status"], [])
    can_issue = document is None and application["status"] in ("approved", "completed")
    return render(
        request, "application.html", status_code=422 if errors else 200,
        a=application, document=document, officials=officials,
        actions=[(s, STATUS_ACTIONS[s]) for s in next_statuses],
        can_issue=can_issue, notice=notice, errors=errors or {}, form=form or {},
        steps=STATUS_STEPS, today=date.today().isoformat(), active="workspace",
    )


@app.get("/workspace/applications/{application_id}", response_class=HTMLResponse)
def application_page(request: Request, application_id: int, done: str = ""):
    notices = {
        "status": "Status updated.",
        "issued": "Document issued and the application marked as completed.",
    }
    return show_application(request, application_id, notice=notices.get(done))


@app.post("/workspace/applications/{application_id}/status")
def application_set_status(application_id: int, new_status: str = Form(...)):
    try:
        with db_cursor() as cur:
            cur.execute("SELECT status FROM application WHERE application_id = %s", (application_id,))
            row = cur.fetchone()
            # Меняем статус, только если такой переход разрешён (например, нельзя вернуть rejected → pending)
            if row and new_status in STATUS_FLOW.get(row["status"], []):
                cur.execute("UPDATE application SET status = %s WHERE application_id = %s",
                            (new_status, application_id))
    except DatabaseError:
        pass
    return RedirectResponse(f"/workspace/applications/{application_id}?done=status", status_code=303)


@app.post("/workspace/applications/{application_id}/document", response_class=HTMLResponse)
def application_issue_document(
    request: Request,
    application_id: int,
    document_type: str = Form(""),
    document_number: str = Form(""),
    expiry_date: str = Form(""),
    processed_by: str = Form(""),
):
    form = {
        "document_type": " ".join(document_type.split()),
        "document_number": document_number.strip().upper(),
        "expiry_date": expiry_date.strip(),
        "processed_by": processed_by,
    }
    errors = {}
    if len(form["document_type"]) < 3:
        errors["document_type"] = "Enter the document type."
    if not re.fullmatch(r"[A-Z0-9-]{4,30}", form["document_number"]):
        errors["document_number"] = "Enter the document number: 4 to 30 letters, digits or hyphens."
    expiry = None
    if form["expiry_date"]:
        try:
            expiry = date.fromisoformat(form["expiry_date"])
            if expiry <= date.today():
                errors["expiry_date"] = "The expiry date must be in the future."
        except ValueError:
            errors["expiry_date"] = "Enter a valid expiry date or leave it empty."
    if not form["processed_by"].isdigit():
        errors["processed_by"] = "Select the official who issues the document."

    if not errors:
        try:
            with db_cursor() as cur:
                cur.execute("SELECT status FROM application WHERE application_id = %s", (application_id,))
                row = cur.fetchone()
                cur.execute("SELECT 1 FROM document WHERE application_id = %s", (application_id,))
                has_doc = cur.fetchone()
                cur.execute("SELECT 1 FROM document WHERE document_number = %s", (form["document_number"],))
                if cur.fetchone():
                    errors["document_number"] = "A document with this number already exists."
                elif row is None or has_doc or row["status"] not in ("approved", "completed"):
                    errors["form"] = "A document can be issued only once, for an approved application."
                else:
                    cur.execute("""
                        INSERT INTO document (application_id, document_type, document_number,
                                              issue_date, expiry_date, status, processed_by)
                        VALUES (%s, %s, %s, CURRENT_DATE, %s, 'issued', %s)
                    """, (application_id, form["document_type"], form["document_number"],
                          expiry, int(form["processed_by"])))
                    cur.execute("UPDATE application SET status = 'completed' WHERE application_id = %s",
                                (application_id,))
        except DatabaseError:
            errors["form"] = "The document was not saved: database error. See the terminal for details."

    if errors:
        return show_application(request, application_id, errors=errors, form=form)
    return RedirectResponse(f"/workspace/applications/{application_id}?done=issued", status_code=303)


# ---------------------------------------------------------------------------
# Список граждан с поиском
# ---------------------------------------------------------------------------
@app.get("/citizens", response_class=HTMLResponse)
def citizens_list(request: Request, q: str = "", page: int = 1):
    lang = get_lang(request)
    q = q.strip()
    page = max(page, 1)
    name = L("c.full_name", lang, has_kk=False)
    where, params = "", []
    if q:
        where = f"WHERE c.full_name ILIKE %s OR {name} ILIKE %s OR c.iin LIKE %s OR c.email ILIKE %s"
        params = [f"%{q}%", f"%{q}%", f"{q}%", f"%{q}%"]
    try:
        with db_cursor() as cur:
            cur.execute(f"SELECT COUNT(*) AS n FROM citizen c {where}", params)
            total = cur.fetchone()["n"]
            cur.execute(f"""
                SELECT c.citizen_id, c.iin, {name} AS full_name, c.birth_date, c.gender,
                       {L('c.address', lang)} AS address,
                       (SELECT COUNT(*) FROM application a WHERE a.citizen_id = c.citizen_id) AS applications,
                       (SELECT phone_number FROM citizen_phone p
                         WHERE p.citizen_id = c.citizen_id ORDER BY p.is_primary DESC, p.phone_id LIMIT 1) AS phone
                FROM citizen c {where}
                ORDER BY 3
                LIMIT %s OFFSET %s
            """, params + [PAGE_SIZE, (page - 1) * PAGE_SIZE])
            rows = cur.fetchall()
    except DatabaseError:
        return db_unavailable(request, "citizens")
    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    return render(request, "citizens.html", rows=rows, total=total, q=q,
                  page=min(page, pages), pages=pages, active="citizens")


# Объявлен ПОСЛЕ /citizens/new, иначе "new" считался бы ИИН
@app.get("/citizens/{iin}", response_class=HTMLResponse)
def citizen_extract(request: Request, iin: str):
    return extract_response(request, iin)


# ---------------------------------------------------------------------------
# Дашборд со статистикой
# ---------------------------------------------------------------------------
@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request):
    lang = get_lang(request)
    try:
        with db_cursor() as cur:
            totals = load_totals(cur)

            cur.execute("SELECT status, COUNT(*) AS n FROM application GROUP BY status")
            by_status_raw = {r["status"]: r["n"] for r in cur.fetchall()}
            by_status = [{"key": k, "label": STATUS_LABELS[k], "n": by_status_raw.get(k, 0)}
                         for k in ["pending", "in_progress", "approved", "completed", "rejected"]]

            cur.execute("""
                SELECT COALESCE(i.type, 'other') AS type, COUNT(*) AS n
                FROM application a
                JOIN service s          ON s.service_id = a.service_id
                LEFT JOIN institution i ON i.institution_id = s.institution_id
                GROUP BY 1 ORDER BY n DESC
            """)
            by_category = [{"label": CATEGORY_NAMES.get(r["type"], r["type"]), "type": r["type"], "n": r["n"]}
                           for r in cur.fetchall()]

            by_month = load_monthly(cur, 6)

            cur.execute(f"""
                SELECT s.service_id, {L('s.service_name', lang)} AS service_name,
                       {L('i.name', lang)} AS institution, COUNT(*) AS n
                FROM application a
                JOIN service s          ON s.service_id = a.service_id
                LEFT JOIN institution i ON i.institution_id = s.institution_id
                GROUP BY s.service_id, i.institution_id
                ORDER BY n DESC, 2
                LIMIT 6
            """)
            top_services = cur.fetchall()

            cur.execute("""
                SELECT COUNT(*) FILTER (WHERE a.status IN ('approved', 'completed')) AS done,
                       COUNT(*) FILTER (WHERE a.status = 'rejected') AS rejected,
                       COALESCE(SUM(s.fee) FILTER (WHERE a.status IN ('approved', 'completed')), 0) AS fees
                FROM application a JOIN service s ON s.service_id = a.service_id
            """)
            outcome = cur.fetchone()
    except DatabaseError:
        return db_unavailable(request, "dashboard")

    decided = outcome["done"] + outcome["rejected"]
    approval_rate = round(100 * outcome["done"] / decided) if decided else None
    return render(request, "dashboard.html", totals=totals, by_status=by_status, by_category=by_category,
                  by_month=by_month, top_services=top_services, fees=outcome["fees"],
                  approval_rate=approval_rate, decided=decided, active="dashboard")


# ---------------------------------------------------------------------------
# Выданный документ: оформленная справка для печати / сохранения в PDF
# ---------------------------------------------------------------------------
@app.get("/documents/{document_id}", response_class=HTMLResponse)
def document_page(request: Request, document_id: int):
    lang = get_lang(request)
    try:
        with db_cursor() as cur:
            cur.execute(f"""
                SELECT d.document_id, d.document_number, d.issue_date, d.expiry_date, d.status,
                       {L('d.document_type', lang)} AS document_type,
                       a.application_id, a.application_date,
                       c.iin, c.birth_date, c.gender,
                       {L('c.full_name', lang, has_kk=False)} AS full_name, {L('c.address', lang)} AS address,
                       {L('s.service_name', lang)} AS service_name,
                       {L('i.name', lang)} AS institution, {L('i.city', lang)} AS city,
                       {L('i.address', lang)} AS institution_address, i.phone AS institution_phone,
                       {L('m.name', lang)} AS ministry,
                       {L('o.full_name', lang, has_kk=False)} AS official, {L('o.position', lang)} AS position
                FROM document d
                JOIN application a      ON a.application_id = d.application_id
                JOIN citizen c          ON c.citizen_id = a.citizen_id
                JOIN service s          ON s.service_id = a.service_id
                LEFT JOIN institution i ON i.institution_id = s.institution_id
                LEFT JOIN ministry m    ON m.ministry_id = i.ministry_id
                LEFT JOIN official o    ON o.official_id = d.processed_by
                WHERE d.document_id = %s
            """, (document_id,))
            doc = cur.fetchone()
    except DatabaseError:
        return db_unavailable(request, "workspace")
    if doc is None:
        return RedirectResponse("/workspace", status_code=303)

    # Код проверки: короткий отпечаток номера документа и ИИН (для отметки «подлинность»)
    import hashlib
    code = hashlib.sha1(f"{doc['document_number']}|{doc['iin']}|{doc['document_id']}".encode()).hexdigest()[:10].upper()
    return render(request, "document.html", d=doc, verify_code=f"{code[:5]}-{code[5:]}",
                  printed_at=datetime.now(), active="workspace")

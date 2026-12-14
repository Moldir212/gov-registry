"""
Исправление тестовых данных, чтобы они выглядели правдоподобно.

Сначала ПРОБНЫЙ запуск — ничего не сохраняет, только показывает, что будет исправлено:
    python3 fix_data.py

Если всё устраивает — запуск с сохранением:
    python3 fix_data.py --apply

Перед изменениями (--apply) все 8 таблиц копируются в схему backup_ГГГГММДД_ЧЧММ.
Как откатить — написано в конце вывода.

Что исправляется:
  1. Граждане и сотрудники: ФИО согласовано с полом (Омаров Тимур Серикович, не «Сериковна»),
     одинаковые ФИО заменяются на уникальные.
  2. Граждане: дата рождения в будущем → берётся из ИИН; ИИН, не совпадающий с датой рождения
     и полом, генерируется заново по правилам казахстанского ИИН (дата + пол/век + номер + контрольная цифра).
  3. Учреждения: тип по названию («Школа №3» → school), министерство по типу учреждения.
  4. Министерства: дубликаты с номерами («Министерство иностранных дел №13») удаляются,
     если у них нет учреждений; у министров — правдоподобные ФИО.
  5. Услуги: сгенерированные «Больничный лист №37» и т. п. заменяются реальными услугами,
     подходящими типу учреждения; лишние дубликаты без заявок удаляются.
  6. Заявки: если у одного человека много одинаковых заявок, лишние распределяются
     между разными гражданами и услугами.
  7. Документы: тип документа соответствует услуге, выдаёт сотрудник того же учреждения,
     дата выдачи не раньше даты заявки, статус соответствует статусу заявки.
  8. Должности сотрудников соответствуют типу учреждения (нет «Учителя» в ЦОН).
  9. Добавляются новые услуги во все категории и пересчитываются переводы EN/KZ (из migrate_i18n.py).
     Отдельно запускать migrate_i18n.py больше не нужно.
"""
import random
import re
import sys
from datetime import date, datetime, timedelta

import psycopg2
from psycopg2.extras import RealDictCursor

from db_config import DB_ADMIN_CONFIG as DB_CONFIG  # settings from .env, no password in code

APPLY = "--apply" in sys.argv
TABLES = ["ministry", "institution", "official", "service", "citizen", "citizen_phone", "application", "document"]
report = {}


def log(section, text):
    report.setdefault(section, []).append(text)


def rnd(seed):
    """Детерминированный генератор: при повторном запуске получаются те же значения."""
    return random.Random(str(seed))


# ---------------------------------------------------------------------------
# Имена
# ---------------------------------------------------------------------------
MALE_FIRST = ["Арман", "Тимур", "Данияр", "Ерлан", "Нурлан", "Айдар", "Бауыржан", "Ержан", "Асхат", "Канат",
              "Максат", "Руслан", "Санжар", "Нурсултан", "Алихан", "Дамир", "Ильяс", "Мирас", "Азамат",
              "Еркебулан", "Жандос", "Олжас", "Серик", "Талгат", "Медет", "Арсен", "Ринат", "Дастан", "Ануар",
              "Бекзат", "Абылай", "Әлихан", "Нұрлан", "Ернар", "Мадияр", "Темирлан", "Даулет", "Ерасыл", "Адиль", "Батыр"]
FEMALE_FIRST = ["Айгерим", "Динара", "Мөлдір", "Камила", "Асель", "Жанна", "Гульнара", "Айжан", "Мадина", "Алия",
                "Дана", "Сауле", "Аружан", "Томирис", "Акбота", "Жансая", "Балнур", "Гаухар", "Индира", "Лаура",
                "Меруерт", "Назерке", "Салтанат", "Улжан", "Асем", "Карина", "Айым", "Диана", "Зарина", "Аида",
                "Айгуль", "Мария", "Анель", "Дильназ", "Еркежан", "Жазира", "Камилла", "Нургуль", "Сабина", "Әйгерім"]
SURNAMES = ["Алиев", "Омаров", "Сериков", "Нурланов", "Смагулов", "Ахметов", "Жумабеков", "Бекболатов", "Касымов",
            "Есенов", "Мустафин", "Исаев", "Ибраимов", "Султанов", "Кенжебаев", "Тулегенов", "Абдрахманов",
            "Байжанов", "Оспанов", "Сагындыков", "Турсунов", "Ермеков", "Жаксылыков", "Калиев", "Муратов",
            "Садыков", "Тлеубаев", "Уалиев", "Шайкенов", "Ергалиев", "Нургалиев", "Амиров", "Бейсенов",
            "Даулетов", "Жакупов", "Искаков", "Кульбаев", "Мамыров", "Рахимов", "Сатпаев", "Темиров", "Утегенов"]
FATHERS = ["Серик", "Нурлан", "Ерлан", "Кайрат", "Болат", "Марат", "Ермек", "Асхат", "Канат", "Бахыт", "Талгат",
           "Даурен", "Жанат", "Мурат", "Айдар", "Ерболат", "Галым", "Рустем", "Самат", "Берик", "Максат", "Арман"]
MALE_SET, FEMALE_SET = set(MALE_FIRST) | set(FATHERS), set(FEMALE_FIRST)


def surname_base(s):
    """Алиева → Алиев, Мустафина → Мустафин"""
    for end in ("ова", "ева", "ёва", "ина", "ына"):
        if s.endswith(end):
            return s[:-1]
    return s


def surname_for(base, gender):
    return base + "а" if gender == "F" and re.search(r"(ов|ев|ёв|ин|ын)$", base) else base


def patronymic(father, gender, soft=None):
    """Серик → Серикович / Сериковна; Али → Алиевич / Алиевна (soft — «е»-форма)"""
    if soft is None:
        soft = father[-1] in "йьаеиоуыэюя"
    return father + (("евич" if soft else "ович") if gender == "M" else ("евна" if soft else "овна"))


def patronymic_parts(p):
    """Сериковна → ("Серик", False), Алиевна → ("Али", True)"""
    m = re.match(r"^(.+?)(ович|евич|овна|евна)$", p)
    return (m.group(1), m.group(2).startswith("е")) if m else (None, None)


def gender_from_name(parts):
    """Пол по ФИО: сначала имя, потом отчество, потом фамилия."""
    if len(parts) >= 2:
        if parts[1] in FEMALE_SET and parts[1] not in MALE_SET:
            return "F"
        if parts[1] in MALE_SET:
            return "M"
    if len(parts) >= 3:
        if parts[2].endswith(("вич", "улы", "ұлы")):
            return "M"
        if parts[2].endswith(("вна", "кызы", "қызы")):
            return "F"
    if parts and re.search(r"(ова|ева|ина|ая)$", parts[0]):
        return "F"
    return None


def fix_name(full_name, gender, seed):
    """Согласует фамилию, имя и отчество с полом. Возвращает новое ФИО или None, если менять не надо."""
    parts = full_name.split()
    if not parts or not re.search("[А-Яа-яӘәҒғҚқҢңӨөҰұҮүІі]", full_name):
        return None                      # латиница или пусто — не трогаем
    g = gender or gender_from_name(parts)
    if g not in ("M", "F"):
        return None
    r = rnd(seed)
    new = list(parts)
    new[0] = surname_for(surname_base(parts[0]), g)
    if len(parts) >= 2:
        first = parts[1]
        if (g == "M" and first in FEMALE_SET) or (g == "F" and first in MALE_SET and first not in FEMALE_SET):
            new[1] = r.choice(MALE_FIRST if g == "M" else FEMALE_FIRST)
    if len(parts) >= 3:
        father, soft = patronymic_parts(parts[2])
        if father:
            new[2] = patronymic(father, g, soft)
    result = " ".join(new)
    return result if result != full_name else None


def unique_name(gender, taken, seed):
    r = rnd(seed)
    for _ in range(500):
        name = " ".join([surname_for(r.choice(SURNAMES), gender),
                         r.choice(MALE_FIRST if gender == "M" else FEMALE_FIRST),
                         patronymic(r.choice(FATHERS), gender)])
        if name not in taken:
            return name
    return None


# ---------------------------------------------------------------------------
# ИИН Казахстана: ГГММДД + век/пол + 4 цифры номера + контрольная цифра
# ---------------------------------------------------------------------------
def iin_check_digit(first11):
    d = [int(c) for c in first11]
    s = sum(w * x for w, x in zip(range(1, 12), d)) % 11
    if s == 10:
        s = sum(w * x for w, x in zip([3, 4, 5, 6, 7, 8, 9, 10, 11, 1, 2], d)) % 11
    return None if s == 10 else s


def iin_century_digit(birth, gender):
    if birth.year < 2000:
        return 3 if gender == "M" else 4
    return 5 if gender == "M" else 6


def iin_date(iin):
    try:
        yy, mm, dd, c = int(iin[0:2]), int(iin[2:4]), int(iin[4:6]), int(iin[6])
        century = {1: 1800, 2: 1800, 3: 1900, 4: 1900, 5: 2000, 6: 2000}.get(c)
        return date(century + yy, mm, dd) if century else None
    except (ValueError, IndexError):
        return None


def iin_matches(iin, birth, gender):
    if not (iin and iin.isdigit() and len(iin) == 12):
        return False
    return iin[:6] == birth.strftime("%y%m%d") and (gender not in ("M", "F") or int(iin[6]) == iin_century_digit(birth, gender))


def make_iin(birth, gender, taken, seed):
    r = rnd(seed)
    head = birth.strftime("%y%m%d") + str(iin_century_digit(birth, gender or "M"))
    for _ in range(2000):
        first11 = head + f"{r.randint(0, 9999):04d}"
        check = iin_check_digit(first11)
        if check is not None and first11 + str(check) not in taken:
            return first11 + str(check)
    return None


# ---------------------------------------------------------------------------
# Учреждения, министерства, должности, услуги
# ---------------------------------------------------------------------------
TYPE_BY_NAME = [
    (r"(больниц|поликлиник|клиник|медицин|госпитал|роддом|диспансер)", "hospital"),
    (r"(школ|гимнази|лицей|колледж|детский сад)", "school"),
    (r"^(цон|центр обслуживания)", "tson"),
    (r"(полици|овд|увд|двд|отдел внутренних)", "police"),
    (r"\bсуд", "court"),
]
MINISTRY_FOR_TYPE = {
    "hospital": "Министерство здравоохранения",
    "school": "Министерство образования",
    "tson": "Министерство цифрового развития, инноваций и аэрокосмической промышленности",
    "police": "Министерство внутренних дел",
    "ministry_office": "Министерство юстиции",
}
POSITIONS = {
    "hospital": ["Главный врач", "Терапевт", "Педиатр", "Хирург", "Медсестра", "Врач общей практики", "Регистратор"],
    "school": ["Директор школы", "Заместитель директора", "Учитель", "Учитель", "Секретарь"],
    "tson": ["Руководитель ЦОН", "Старший специалист ЦОН", "Специалист ЦОН", "Специалист ЦОН", "Оператор"],
    "police": ["Начальник отделения", "Участковый инспектор", "Инспектор", "Следователь"],
    "court": ["Судья", "Секретарь суда", "Помощник судьи"],
    "ministry_office": ["Руководитель", "Главный специалист", "Ведущий специалист", "Юрист"],
    "other": ["Руководитель", "Специалист", "Главный специалист"],
}
# Реальные услуги по типам: (название, описание, вид услуги, стоимость, тип выдаваемого документа)
SERVICES = {
    "tson": [
        ("Выдача удостоверения личности", "Получение / замена удостоверения личности", "Документы", 0, "Удостоверение личности"),
        ("Выдача водительского удостоверения", "Получение водительских прав", "Транспорт", 1500, "Водительское удостоверение"),
        ("Регистрация по месту жительства", "Постоянная прописка", "Регистрация", 500, "Адресная справка"),
        ("Регистрация транспортного средства", "Постановка автомобиля на учёт", "Транспорт", 2500, "Свидетельство о регистрации ТС"),
        ("Справка о несудимости", "Справка об отсутствии судимости", "Справки", 1000, "Справка о несудимости"),
        ("Справка о составе семьи", "Справка о составе семьи", "Справки", 200, "Справка о составе семьи"),
        ("Получение адресной справки", "Справка о зарегистрированном месте жительства", "Справки", 0, "Адресная справка"),
        ("Регистрация рождения ребёнка", "Выдача свидетельства о рождении", "ЗАГС", 0, "Свидетельство о рождении"),
        ("Регистрация брака", "Государственная регистрация брака", "ЗАГС", 3932, "Свидетельство о браке"),
        ("Выдача паспорта гражданина РК", "Паспорт для выезда за рубеж", "Документы", 8000, "Паспорт"),
        ("Выдача справки с места работы", "Справка для предъявления по месту требования", "Справки", 300, "Справка с места работы"),
    ],
    "hospital": [
        ("Приём терапевта", "Первичный приём врача-терапевта", "Медицинская", 0, "Направление"),
        ("Приём педиатра", "Приём детского врача", "Медицинская", 0, "Направление"),
        ("Выдача больничного листа", "Оформление листа нетрудоспособности", "Медицинская", 0, "Больничный лист"),
        ("Прикрепление к поликлинике", "Выбор поликлиники для первичной медицинской помощи", "Медицинская", 0, "Справка"),
        ("Медицинская справка 086/у", "Справка для учёбы и работы", "Медицинская", 3500, "Медицинская справка"),
        ("Вакцинация", "Плановая и сезонная вакцинация", "Медицинская", 0, "Справка"),
        ("Запись на анализы", "Общий анализ крови и мочи по направлению врача", "Медицинская", 0, "Направление"),
    ],
    "school": [
        ("Запись ребёнка в первый класс", "Зачисление в 1 класс", "Образование", 0, "Справка"),
        ("Перевод в другую школу", "Перевод ученика в течение учебного года", "Образование", 0, "Справка"),
        ("Справка с места учёбы", "Подтверждение обучения в школе", "Справки", 0, "Справка"),
        ("Запись в кружки и секции", "Бесплатные кружки при школе", "Образование", 0, "Справка"),
        ("Выдача дубликата аттестата", "При утере или повреждении аттестата", "Документы", 1000, "Аттестат"),
    ],
    "police": [
        ("Справка о несудимости", "Для трудоустройства, визы и усыновления", "Справки", 0, "Справка о несудимости"),
        ("Заявление об утере документов", "Утеря паспорта, удостоверения или прав", "Правоохранительная", 0, "Справка"),
        ("Запись на экзамен на водительские права", "Теоретический и практический экзамен", "Транспорт", 2000, "Водительское удостоверение"),
        ("Справка о ДТП", "Для страховой компании", "Справки", 0, "Справка"),
    ],
    "court": [
        ("Подача искового заявления", "Электронная подача иска в суд", "Судебная", 3932, "Решение суда"),
        ("Получение копии судебного акта", "Заверенная копия решения или приговора", "Судебная", 0, "Решение суда"),
        ("Ознакомление с материалами дела", "Для сторон по делу и их представителей", "Судебная", 0, "Справка"),
    ],
    "ministry_office": [
        ("Апостилирование документов", "Для использования документов за рубежом", "Юридическая", 2000, "Справка"),
        ("Регистрация юридического лица", "Государственная регистрация ТОО и АО", "Бизнес", 6000, "Свидетельство о регистрации"),
        ("Лицензия на образовательную деятельность", "Для школ, колледжей и учебных центров", "Лицензирование", 10000, "Лицензия"),
    ],
}
DOC_BY_SERVICE = {name: doc for items in SERVICES.values() for name, _, _, _, doc in items}
DOC_VALID_YEARS = {"Удостоверение личности": 10, "Паспорт": 10, "Водительское удостоверение": 10,
                   "Справка о несудимости": 1, "Медицинская справка": 1, "Лицензия": 5}
GENERATED = re.compile(r"\s*№\s*\d+$")


# ---------------------------------------------------------------------------
# Шаги
# ---------------------------------------------------------------------------
def backup(cur):
    schema = "backup_" + datetime.now().strftime("%Y%m%d_%H%M")
    cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    for t in TABLES:
        cur.execute(f"DROP TABLE IF EXISTS {schema}.{t}")
        cur.execute(f"CREATE TABLE {schema}.{t} AS TABLE public.{t}")
    return schema


def fix_citizens(cur):
    cur.execute("SELECT citizen_id, iin, full_name, birth_date, gender FROM citizen ORDER BY citizen_id")
    rows = cur.fetchall()
    taken_names, taken_iins = set(), {r["iin"] for r in rows}
    today = date.today()
    for r in rows:
        cid, name, gender, birth, iin = r["citizen_id"], r["full_name"], r["gender"], r["birth_date"], r["iin"]
        updates = {}
        # пол, если не указан
        if gender not in ("M", "F"):
            g = gender_from_name(name.split())
            if g:
                updates["gender"] = gender = g
        # дата рождения в будущем → из ИИН
        if birth > today:
            from_iin = iin_date(iin)
            if from_iin and from_iin <= today:
                updates["birth_date"] = birth = from_iin
                log("Граждане: дата рождения", f"{name}: {r['birth_date']} → {birth} (по ИИН)")
        # ФИО по полу
        fixed = fix_name(name, gender, ("c", cid))
        if fixed:
            log("Граждане: ФИО по полу", f"{name} → {fixed}")
            name = fixed
        # дубли ФИО
        if name in taken_names and gender in ("M", "F"):
            new = unique_name(gender, taken_names, ("cu", cid))
            if new:
                log("Граждане: дубликаты ФИО", f"{name} (ИИН {iin}) → {new}")
                name = new
        if name != r["full_name"]:
            updates["full_name"] = name
        taken_names.add(name)
        # ИИН по дате рождения и полу
        if not iin_matches(iin, birth, gender):
            new_iin = make_iin(birth, gender, taken_iins, ("i", cid))
            if new_iin:
                log("Граждане: ИИН", f"{name}: {iin} → {new_iin}")
                taken_iins.discard(iin); taken_iins.add(new_iin)
                updates["iin"] = new_iin
        if updates:
            sets = ", ".join(f"{k} = %s" for k in updates)
            cur.execute(f"UPDATE citizen SET {sets} WHERE citizen_id = %s", list(updates.values()) + [cid])


def fix_institutions_and_ministries(cur):
    # 1. тип учреждения по названию
    cur.execute("SELECT institution_id, name, type, ministry_id FROM institution")
    for r in cur.fetchall():
        low = r["name"].lower()
        for pattern, itype in TYPE_BY_NAME:
            if re.search(pattern, low):
                if itype != r["type"]:
                    cur.execute("UPDATE institution SET type = %s WHERE institution_id = %s", (itype, r["institution_id"]))
                    log("Учреждения: тип", f"{r['name']}: {r['type']} → {itype}")
                break
    # 2. министерство по типу учреждения
    for itype, ministry in MINISTRY_FOR_TYPE.items():
        cur.execute("SELECT ministry_id FROM ministry WHERE name = %s", (ministry,))
        row = cur.fetchone()
        if row is None:
            cur.execute("INSERT INTO ministry (name, established_year) VALUES (%s, 1991) RETURNING ministry_id", (ministry,))
            row = cur.fetchone()
            log("Министерства: добавлено", ministry)
        mid = row["ministry_id"]
        cur.execute("""
            UPDATE institution SET ministry_id = %s
            WHERE type = %s AND (ministry_id IS NULL OR ministry_id <> %s)
            RETURNING name
        """, (mid, itype, mid))
        n = len(cur.fetchall())
        if n:
            log("Учреждения: министерство", f"{n} учреждений типа {itype} → {ministry}")
    cur.execute("UPDATE institution SET ministry_id = NULL WHERE type = 'court' AND ministry_id IS NOT NULL")
    # 3. удалить министерства-дубликаты с номером, у которых нет учреждений
    cur.execute("""
        DELETE FROM ministry m
        WHERE m.name ~ '№\\s*\\d+$'
          AND NOT EXISTS (SELECT 1 FROM institution i WHERE i.ministry_id = m.ministry_id)
        RETURNING name
    """)
    deleted = cur.fetchall()
    if deleted:
        log("Министерства: удалены дубликаты", f"{len(deleted)} шт., например: {', '.join(d['name'] for d in deleted[:5])}")
    # 4. ФИО министров: латиница, мусор и повторы → правдоподобные «Фамилия И. О.»
    cur.execute("SELECT ministry_id, name, minister_name FROM ministry ORDER BY ministry_id")
    seen = set()
    for r in cur.fetchall():
        mn = r["minister_name"] or ""
        bad = (not mn) or re.search("[A-Za-z]", mn) or mn in seen
        if bad:
            g = rnd(("m", r["ministry_id"])).choice(["M", "M", "F"])
            rr = rnd(("mn", r["ministry_id"]))
            for _ in range(100):
                new = f"{surname_for(rr.choice(SURNAMES), g)} {rr.choice(MALE_FIRST if g == 'M' else FEMALE_FIRST)[0]}. {rr.choice(FATHERS)[0]}."
                if new not in seen:
                    break
            cur.execute("UPDATE ministry SET minister_name = %s WHERE ministry_id = %s", (new, r["ministry_id"]))
            log("Министерства: министры", f"{r['name']}: «{mn}» → {new}")
            mn = new
        seen.add(mn)


def fix_services(cur):
    cur.execute("""
        SELECT s.service_id, s.service_name, s.institution_id, COALESCE(i.type, 'other') AS type, i.name AS inst,
               (SELECT COUNT(*) FROM application a WHERE a.service_id = s.service_id) AS apps
        FROM service s LEFT JOIN institution i ON i.institution_id = s.institution_id
        ORDER BY s.service_id
    """)
    rows = cur.fetchall()
    names_at = {}
    for r in rows:
        if not GENERATED.search(r["service_name"]):
            names_at.setdefault(r["institution_id"], set()).add(r["service_name"])
    for r in rows:
        name = r["service_name"]
        pool = SERVICES.get(r["type"], [])
        wrong_type = r["type"] in SERVICES and name not in {p[0] for p in pool} and name in DOC_BY_SERVICE
        if not GENERATED.search(name) and not wrong_type:
            continue
        used = names_at.setdefault(r["institution_id"], set())
        free = [p for p in pool if p[0] not in used]
        if free:
            p = free[0]
            cur.execute("""
                UPDATE service SET service_name = %s, description = %s, service_type = %s, fee = %s
                WHERE service_id = %s
            """, (p[0], p[1], p[2], p[3], r["service_id"]))
            used.add(p[0])
            log("Услуги: заменены на реальные", f"{name} ({r['inst']}) → {p[0]}")
        elif r["apps"] == 0:
            cur.execute("DELETE FROM service WHERE service_id = %s", (r["service_id"],))
            log("Услуги: удалены лишние дубликаты", f"{name} ({r['inst']})")
        else:
            # заявки переносим на другую услугу того же учреждения и удаляем дубликат
            cur.execute("""SELECT service_id FROM service WHERE institution_id = %s AND service_id <> %s
                           AND service_name !~ '№\\s*\\d+$' ORDER BY service_id LIMIT 1""",
                        (r["institution_id"], r["service_id"]))
            other = cur.fetchone()
            if other:
                cur.execute("UPDATE application SET service_id = %s WHERE service_id = %s", (other["service_id"], r["service_id"]))
                cur.execute("DELETE FROM service WHERE service_id = %s", (r["service_id"],))
                log("Услуги: объединены дубликаты", f"{name} ({r['inst']}) — заявки перенесены")


def fix_applications(cur):
    cur.execute("SELECT citizen_id FROM citizen ORDER BY citizen_id")
    citizens = [r["citizen_id"] for r in cur.fetchall()]
    cur.execute("SELECT service_id FROM service ORDER BY service_id")
    services = [r["service_id"] for r in cur.fetchall()]
    cur.execute("""
        SELECT application_id, citizen_id, service_id,
               ROW_NUMBER() OVER (PARTITION BY citizen_id, service_id ORDER BY application_date, application_id) AS k
        FROM application
    """)
    moved = 0
    for r in cur.fetchall():
        if r["k"] <= 2:
            continue                       # две одинаковые заявки у человека — нормально
        rr = rnd(("a", r["application_id"]))
        cur.execute("UPDATE application SET citizen_id = %s, service_id = %s, comment = NULL WHERE application_id = %s",
                    (rr.choice(citizens), rr.choice(services), r["application_id"]))
        moved += 1
    if moved:
        log("Заявки: распределены", f"{moved} повторяющихся заявок одного человека распределены между разными гражданами и услугами")


def fix_officials(cur):
    cur.execute("""
        SELECT o.official_id, o.full_name, o.position, o.institution_id, COALESCE(i.type, 'other') AS type
        FROM official o LEFT JOIN institution i ON i.institution_id = o.institution_id
        ORDER BY o.institution_id, o.official_id
    """)
    rows = cur.fetchall()
    taken = set()
    first_at = {}
    for r in rows:
        oid, name = r["official_id"], r["full_name"]
        updates = {}
        fixed = fix_name(name, None, ("o", oid))
        if fixed:
            log("Сотрудники: ФИО по полу", f"{name} → {fixed}")
            name = fixed
        if name in taken:
            g = gender_from_name(name.split()) or "M"
            new = unique_name(g, taken, ("ou", oid))
            if new:
                log("Сотрудники: дубликаты ФИО", f"{name} → {new}")
                name = new
        taken.add(name)
        if name != r["full_name"]:
            updates["full_name"] = name
        pool = POSITIONS.get(r["type"], POSITIONS["other"])
        if r["position"] not in pool:
            is_first = r["institution_id"] not in first_at
            new_pos = pool[0] if is_first else rnd(("p", oid)).choice(pool[1:])
            updates["position"] = new_pos
            log("Сотрудники: должность по типу учреждения", f"{name}: {r['position']} → {new_pos}")
        first_at.setdefault(r["institution_id"], oid)
        if updates:
            sets = ", ".join(f"{k} = %s" for k in updates)
            cur.execute(f"UPDATE official SET {sets} WHERE official_id = %s", list(updates.values()) + [oid])


def fix_documents(cur):
    cur.execute("""
        SELECT d.document_id, d.document_type, d.issue_date, d.expiry_date, d.status, d.processed_by,
               a.application_date, a.status AS app_status, s.service_name, s.institution_id,
               (SELECT o.institution_id FROM official o WHERE o.official_id = d.processed_by) AS official_inst
        FROM document d
        JOIN application a ON a.application_id = d.application_id
        JOIN service s     ON s.service_id = a.service_id
    """)
    today = date.today()
    changed = 0
    for r in cur.fetchall():
        rr = rnd(("d", r["document_id"]))
        upd = {}
        doc_type = DOC_BY_SERVICE.get(r["service_name"])
        if doc_type and doc_type != r["document_type"]:
            upd["document_type"] = doc_type
        if r["official_inst"] != r["institution_id"]:
            cur.execute("SELECT official_id FROM official WHERE institution_id = %s ORDER BY official_id", (r["institution_id"],))
            staff = [o["official_id"] for o in cur.fetchall()]
            upd["processed_by"] = rr.choice(staff) if staff else None
        decided = r["app_status"] in ("approved", "completed")
        want_status = "issued" if decided else ("cancelled" if r["app_status"] == "rejected" else "draft")
        if r["status"] != "expired" and r["status"] != want_status:
            upd["status"] = want_status
        if want_status == "issued":
            issue = r["issue_date"]
            if issue is None or issue < r["application_date"] or issue > today:
                issue = min(r["application_date"] + timedelta(days=rr.randint(1, 10)), today)
                upd["issue_date"] = issue
            years = DOC_VALID_YEARS.get(doc_type or r["document_type"])
            if years and (r["expiry_date"] is None or r["expiry_date"] <= issue):
                upd["expiry_date"] = issue.replace(year=issue.year + years) if not (issue.month == 2 and issue.day == 29) else issue + timedelta(days=365 * years)
        else:
            if r["issue_date"] is not None:
                upd["issue_date"] = None
            if r["expiry_date"] is not None:
                upd["expiry_date"] = None
        if upd:
            sets = ", ".join(f"{k} = %s" for k in upd)
            cur.execute(f"UPDATE document SET {sets} WHERE document_id = %s", list(upd.values()) + [r["document_id"]])
            changed += 1
    if changed:
        log("Документы: согласованы с заявками и услугами", f"исправлено документов: {changed}")


def refresh_translations(cur):
    try:
        import migrate_i18n
    except ImportError:
        log("Переводы", "migrate_i18n.py не найден — переводы не обновлены")
        return
    migrate_i18n.FORCE = True
    migrate_i18n.add_columns(cur)
    # новые учреждения и услуги (уже после исправления типов учреждений)
    ni = migrate_i18n.add_institutions(cur)
    ns = migrate_i18n.add_services(cur)
    if ni or ns:
        log("Новые данные", f"добавлено учреждений: {ni}, услуг: {ns}")
    n = migrate_i18n.fill_translations(cur)
    log("Переводы", f"переводы EN/KZ пересчитаны для {n} записей")
    if migrate_i18n.missed:
        for kind, values in migrate_i18n.missed.items():
            log("Переводы: только транслитерация (пришли мне)", f"[{kind}] " + "; ".join(sorted(values)[:15]))


def counts(cur):
    out = {}
    for t in TABLES:
        cur.execute(f"SELECT COUNT(*) AS n FROM {t}")
        out[t] = cur.fetchone()["n"]
    return out


def main():
    conn = psycopg2.connect(**DB_CONFIG)
    cur = conn.cursor(cursor_factory=RealDictCursor)
    before = counts(cur)
    schema = backup(cur) if APPLY else None
    try:
        fix_institutions_and_ministries(cur)
        fix_services(cur)
        fix_applications(cur)
        fix_citizens(cur)
        fix_officials(cur)
        fix_documents(cur)
        refresh_translations(cur)
        after = counts(cur)
    except Exception:
        conn.rollback()
        conn.close()
        print("\nОШИБКА — ничего не изменено. Пришли этот текст:")
        raise

    for section, lines in report.items():
        print(f"\n== {section}: {len(lines)}")
        for line in lines[:12]:
            print("   ", line)
        if len(lines) > 12:
            print(f"    … и ещё {len(lines) - 12}")
    print("\nЗаписей в таблицах (до → после):")
    for t in TABLES:
        print(f"   {t:14} {before[t]:>5} → {after[t]}")

    if APPLY:
        conn.commit()
        print(f"\nГотово, изменения сохранены. Резервная копия: схема {schema} (в pgAdmin: Schemas → {schema}).")
        print("Откатить всё (выполнить в pgAdmin → Query Tool):")
        print("   TRUNCATE public.document, public.application, public.citizen_phone, public.citizen,")
        print("            public.official, public.service, public.institution, public.ministry;")
        for t in ["ministry", "institution", "official", "service", "citizen", "citizen_phone", "application", "document"]:
            print(f"   INSERT INTO public.{t} SELECT * FROM {schema}.{t};")
    else:
        conn.rollback()
        print("\nЭто был ПРОБНЫЙ запуск — ничего не сохранено.")
        print("Чтобы применить исправления:  python3 fix_data.py --apply")
    conn.close()


if __name__ == "__main__":
    main()

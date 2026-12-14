"""
Перевод данных базы на английский и казахский + новые услуги.

Запуск (один раз, повторный запуск безопасен):
    python3 migrate_i18n.py

Что делает:
  1. Добавляет колонки с переводами (*_en, *_kk) в таблицы service, institution, ministry,
     official, citizen, document. Русские данные НЕ меняются.
  2. Заполняет переводы: по словарю, по шаблонам («Школа №3» → «School No. 3»),
     адреса — по правилам, ФИО — латиницей (транслитерация).
     Уже заполненные переводы не трогает (можно править их вручную в pgAdmin).
     Чтобы перевести всё заново:  python3 migrate_i18n.py --force
  3. Добавляет новые услуги во все категории (и учреждения для судов и министерств,
     если их ещё нет). Дубликаты не создаются.
  4. В конце печатает значения, которые перевелись только транслитерацией —
     их стоит проверить.
"""
import re
import sys

import psycopg2
from psycopg2.extras import RealDictCursor

from db_config import DB_ADMIN_CONFIG as DB_CONFIG  # settings from .env, no password in code

FORCE = "--force" in sys.argv

# ---------------------------------------------------------------------------
# Транслитерация (ФИО, названия улиц и всё, чего нет в словаре)
# ---------------------------------------------------------------------------
TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh",
    "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    # казахские буквы
    "ә": "a", "ғ": "g", "қ": "k", "ң": "ng", "ө": "o", "ұ": "u", "ү": "u", "һ": "h", "і": "i",
}


def translit(text: str) -> str:
    out = []
    for i, ch in enumerate(text):
        low = ch.lower()
        if low not in TRANSLIT:
            out.append(ch)
            continue
        lat = TRANSLIT[low]
        # "е" в начале слова и после гласной читается как "ye": Елена → Yelena
        if low == "е" and (i == 0 or not text[i - 1].isalpha() or text[i - 1].lower() in "аеёиоуыэюяьъ"):
            lat = "ye"
        if ch.isupper() and lat:
            lat = lat[0].upper() + lat[1:]
        out.append(lat)
    return "".join(out)


# ---------------------------------------------------------------------------
# Словари: русский → (английский, казахский)
# ---------------------------------------------------------------------------
CITIES = {
    "Алматы": ("Almaty", "Алматы"), "Астана": ("Astana", "Астана"), "Караганда": ("Karaganda", "Қарағанды"),
    "Шымкент": ("Shymkent", "Шымкент"), "Актобе": ("Aktobe", "Ақтөбе"), "Павлодар": ("Pavlodar", "Павлодар"),
    "Атырау": ("Atyrau", "Атырау"), "Костанай": ("Kostanay", "Қостанай"), "Тараз": ("Taraz", "Тараз"),
    "Усть-Каменогорск": ("Oskemen", "Өскемен"), "Семей": ("Semey", "Семей"), "Актау": ("Aktau", "Ақтау"),
    "Кызылорда": ("Kyzylorda", "Қызылорда"), "Петропавловск": ("Petropavl", "Петропавл"),
    "Уральск": ("Oral", "Орал"), "Туркестан": ("Turkistan", "Түркістан"),
    "Талдыкорган": ("Taldykorgan", "Талдықорған"), "Кокшетау": ("Kokshetau", "Көкшетау"),
    "Жезказган": ("Zhezkazgan", "Жезқазған"), "Экибастуз": ("Ekibastuz", "Екібастұз"),
}

# Названия услуг, описания, документы, должности, типы услуг
PHRASES = {
    # услуги
    "Приём терапевта": ("General practitioner appointment", "Терапевт қабылдауы"),
    "Приём педиатра": ("Paediatrician appointment", "Педиатр қабылдауы"),
    "Выдача больничного листа": ("Issue of a sick leave certificate", "Еңбекке жарамсыздық парағын беру"),
    "Больничный лист": ("Sick leave certificate", "Еңбекке жарамсыздық парағы"),
    "Выдача водительского удостоверения": ("Issue of a driving licence", "Жүргізуші куәлігін беру"),
    "Водительские права": ("Driving licence", "Жүргізуші куәлігі"),
    "Водительское удостоверение": ("Driving licence", "Жүргізуші куәлігі"),
    "Выдача справки с места работы": ("Employment certificate", "Жұмыс орнынан анықтама беру"),
    "Выдача удостоверения личности": ("Issue of an identity card", "Жеке куәлік беру"),
    "Регистрация по месту жительства": ("Registration of residence", "Тұрғылықты жері бойынша тіркеу"),
    "Регистрация транспортного средства": ("Vehicle registration", "Көлік құралын тіркеу"),
    "Справка о несудимости": ("Certificate of no criminal record", "Сотталмағандығы туралы анықтама"),
    "Справка о составе семьи": ("Family composition certificate", "Отбасы құрамы туралы анықтама"),
    "Запись в школу": ("School enrolment", "Мектепке жазылу"),
    "Запись ребёнка в первый класс": ("Enrolment in the first grade", "Баланы бірінші сыныпқа жазу"),
    "Запись ребенка в первый класс": ("Enrolment in the first grade", "Баланы бірінші сыныпқа жазу"),
    # описания
    "Первичный приём врача-терапевта": ("Initial appointment with a general practitioner", "Терапевт дәрігердің алғашқы қабылдауы"),
    "Приём детского врача": ("Appointment with a children’s doctor", "Балалар дәрігерінің қабылдауы"),
    "Оформление листа нетрудоспособности": ("Issue of a certificate of temporary incapacity", "Еңбекке уақытша жарамсыздық парағын рәсімдеу"),
    "Получение водительских прав": ("Obtaining a driving licence", "Жүргізуші куәлігін алу"),
    "Справка для предъявления по месту требования": ("Certificate to present on request", "Талап етілетін жерге ұсынуға арналған анықтама"),
    "Получение / замена удостоверения личности": ("Issue or replacement of an identity card", "Жеке куәлікті алу / ауыстыру"),
    "Постоянная прописка": ("Permanent registration", "Тұрақты тіркеу"),
    "Постановка автомобиля на учёт": ("Registering a car", "Автокөлікті есепке қою"),
    "Постановка автомобиля на учет": ("Registering a car", "Автокөлікті есепке қою"),
    "Справка об отсутствии судимости": ("Certificate confirming no criminal record", "Сотталғандығының жоқтығы туралы анықтама"),
    "Запись ребёнка в школу": ("Enrolling a child in school", "Баланы мектепке жазу"),
    "Запись ребенка в школу": ("Enrolling a child in school", "Баланы мектепке жазу"),
    "Зачисление в 1 класс": ("Enrolment in grade 1", "1-сыныпқа қабылдау"),
    # типы услуг
    "Медицинская": ("Medical", "Медициналық"),
    "Медицинские": ("Medical", "Медициналық"),
    "Справки": ("Certificates", "Анықтамалар"),
    "Транспорт": ("Transport", "Көлік"),
    "Документы": ("Documents", "Құжаттар"),
    "Регистрация": ("Registration", "Тіркеу"),
    "Образование": ("Education", "Білім беру"),
    "Образовательная": ("Education", "Білім беру"),
    "Социальная": ("Social", "Әлеуметтік"),
    "Правоохранительная": ("Law enforcement", "Құқық қорғау"),
    "Полиция": ("Police", "Полиция"),
    "Судебная": ("Judicial", "Сот"),
    "ЗАГС": ("Civil registry", "АХАЖ"),
    "Бизнес": ("Business", "Бизнес"),
    "Лицензирование": ("Licensing", "Лицензиялау"),
    "Юридическая": ("Legal", "Заңдық"),
    # документы
    "Удостоверение личности": ("Identity card", "Жеке куәлік"),
    "Справка": ("Certificate", "Анықтама"),
    "Справка с места работы": ("Employment certificate", "Жұмыс орнынан анықтама"),
    "Свидетельство о регистрации ТС": ("Vehicle registration certificate", "Көлік құралын тіркеу куәлігі"),
    "Свидетельство о регистрации": ("Registration certificate", "Тіркеу туралы куәлік"),
    "Адресная справка": ("Address certificate", "Мекенжай анықтамасы"),
    "Медицинская справка": ("Medical certificate", "Медициналық анықтама"),
    "Направление": ("Referral", "Жолдама"),
    "Свидетельство о рождении": ("Birth certificate", "Туу туралы куәлік"),
    "Свидетельство о браке": ("Marriage certificate", "Неке туралы куәлік"),
    "Паспорт": ("Passport", "Паспорт"),
    "Аттестат": ("School leaving certificate", "Аттестат"),
    "Лицензия": ("Licence", "Лицензия"),
    "Решение суда": ("Court decision", "Сот шешімі"),
    # должности
    "Главный врач": ("Chief physician", "Бас дәрігер"),
    "Терапевт": ("General practitioner", "Терапевт"),
    "Педиатр": ("Paediatrician", "Педиатр"),
    "Хирург": ("Surgeon", "Хирург"),
    "Медсестра": ("Nurse", "Мейірбике"),
    "Врач": ("Doctor", "Дәрігер"),
    "Учитель": ("Teacher", "Мұғалім"),
    "Директор": ("Director", "Директор"),
    "Директор школы": ("School principal", "Мектеп директоры"),
    "Завуч": ("Deputy principal", "Оқу ісінің меңгерушісі"),
    "Заместитель директора": ("Deputy director", "Директордың орынбасары"),
    "Специалист": ("Specialist", "Маман"),
    "Специалист ЦОН": ("Public Service Centre specialist", "ХҚКО маманы"),
    "Старший специалист": ("Senior specialist", "Аға маман"),
    "Старший специалист ЦОН": ("Senior Public Service Centre specialist", "ХҚКО аға маманы"),
    "Главный специалист": ("Chief specialist", "Бас маман"),
    "Ведущий специалист": ("Lead specialist", "Жетекші маман"),
    "Начальник отдела": ("Head of department", "Бөлім бастығы"),
    "Руководитель": ("Head", "Басшы"),
    "Руководитель ЦОН": ("Head of the Public Service Centre", "ХҚКО басшысы"),
    "Оператор": ("Operator", "Оператор"),
    "Инспектор": ("Inspector", "Инспектор"),
    "Участковый инспектор": ("District police inspector", "Учаскелік инспектор"),
    "Следователь": ("Investigator", "Тергеуші"),
    "Начальник отделения": ("Head of police station", "Бөлімше бастығы"),
    "Судья": ("Judge", "Судья"),
    "Секретарь": ("Secretary", "Хатшы"),
    "Секретарь суда": ("Court secretary", "Сот хатшысы"),
    "Юрист": ("Lawyer", "Заңгер"),
    "Бухгалтер": ("Accountant", "Бухгалтер"),
}

MINISTRIES = {
    "здравоохранения": ("Healthcare", "Денсаулық сақтау"),
    "юстиции": ("Justice", "Әділет"),
    "внутренних дел": ("Internal Affairs", "Ішкі істер"),
    "образования": ("Education", "Білім"),
    "просвещения": ("Education", "Оқу-ағарту"),
    "образования и науки": ("Education and Science", "Білім және ғылым"),
    "науки и высшего образования": ("Science and Higher Education", "Ғылым және жоғары білім"),
    "иностранных дел": ("Foreign Affairs", "Сыртқы істер"),
    "труда": ("Labour and Social Protection", "Еңбек және халықты әлеуметтік қорғау"),
    "труда и социальной защиты населения": ("Labour and Social Protection", "Еңбек және халықты әлеуметтік қорғау"),
    "финансов": ("Finance", "Қаржы"),
    "обороны": ("Defence", "Қорғаныс"),
    "национальной экономики": ("National Economy", "Ұлттық экономика"),
    "экономики": ("Economy", "Экономика"),
    "культуры": ("Culture", "Мәдениет"),
    "культуры и информации": ("Culture and Information", "Мәдениет және ақпарат"),
    "информации": ("Information", "Ақпарат"),
    "энергетики": ("Energy", "Энергетика"),
    "сельского хозяйства": ("Agriculture", "Ауыл шаруашылығы"),
    "транспорта": ("Transport", "Көлік"),
    "цифрового развития": ("Digital Development", "Цифрлық даму"),
    "цифрового развития, инноваций и аэрокосмической промышленности": ("Digital Development, Innovation and Aerospace Industry", "Цифрлық даму, инновациялар және аэроғарыш өнеркәсібі"),
    "экологии": ("Ecology", "Экология"),
    "экологии и природных ресурсов": ("Ecology and Natural Resources", "Экология және табиғи ресурстар"),
    "туризма и спорта": ("Tourism and Sports", "Туризм және спорт"),
    "промышленности и строительства": ("Industry and Construction", "Өнеркәсіп және құрылыс"),
    "промышленности": ("Industry", "Өнеркәсіп"),
    "торговли и интеграции": ("Trade and Integration", "Сауда және интеграция"),
    "торговли": ("Trade", "Сауда"),
    "по чрезвычайным ситуациям": ("Emergency Situations", "Төтенше жағдайлар"),
    "чрезвычайных ситуаций": ("Emergency Situations", "Төтенше жағдайлар"),
    "водных ресурсов и ирригации": ("Water Resources and Irrigation", "Су ресурстары және ирригация"),
    "водных ресурсов": ("Water Resources", "Су ресурстары"),
}

# Учреждения: шаблон «<вид> №N» или «<вид> <город>»
INSTITUTION_KINDS = {
    "Городская больница": ("City Hospital", "қалалық аурухана"),
    "Областная больница": ("Regional Hospital", "облыстық аурухана"),
    "Больница": ("Hospital", "аурухана"),
    "Поликлиника": ("Polyclinic", "емхана"),
    "Детская поликлиника": ("Children’s Polyclinic", "балалар емханасы"),
    "Школа": ("School", "мектеп"),
    "Школа-гимназия": ("School-Gymnasium", "мектеп-гимназия"),
    "Школа-лицей": ("School-Lyceum", "мектеп-лицей"),
    "Гимназия": ("Gymnasium", "гимназия"),
    "Лицей": ("Lyceum", "лицей"),
    "Отделение полиции": ("Police Station", "полиция бөлімшесі"),
    "Отдел полиции": ("Police Department", "полиция бөлімі"),
    "Суд": ("Court", "сот"),
    "Детский сад": ("Kindergarten", "балабақша"),
}
PREFIX_KINDS = {  # «ЦОН Алматы» → «Public Service Centre, Almaty»
    "ЦОН": ("Public Service Centre", "ХҚКО"),
    "Департамент полиции": ("Police Department", "Полиция департаменті"),
    "Управление полиции": ("Police Department", "Полиция басқармасы"),
    "Акимат": ("Akimat", "Әкімдігі"),
}

NO_RE = re.compile(r"^(.*?)\s*№\s*(\d+)$")

missed = {}   # что перевелось только транслитерацией


def note_miss(kind, value):
    missed.setdefault(kind, set()).add(value)


def tr_phrase(ru, kind="phrase"):
    """Фразы: словарь, потом шаблон «… №N», иначе транслитерация."""
    if ru is None:
        return None, None
    text = " ".join(ru.split())
    if text in PHRASES:
        return PHRASES[text]
    m = NO_RE.match(text)
    if m and m.group(1) in PHRASES:
        en, kk = PHRASES[m.group(1)]
        return f"{en} No. {m.group(2)}", f"№{m.group(2)} {kk[0].lower() + kk[1:]}"
    note_miss(kind, text)
    return translit(text), None


def tr_city(ru):
    if ru is None:
        return None, None
    if ru in CITIES:
        return CITIES[ru]
    note_miss("city", ru)
    return translit(ru), None


def tr_ministry(ru):
    text = " ".join(ru.split())
    num = ""
    m = NO_RE.match(text)
    if m:
        text, num = m.group(1), m.group(2)
    if text.startswith("Министерство "):
        topic = text[len("Министерство "):]
        if topic in MINISTRIES:
            en, kk = MINISTRIES[topic]
            en, kk = f"Ministry of {en}", f"{kk} министрлігі"
            if num:
                en, kk = f"{en} No. {num}", f"№{num} {kk}"
            return en, kk
    note_miss("ministry", ru)
    return translit(ru), None


def tr_institution(ru):
    text = " ".join(ru.split())
    m = NO_RE.match(text)
    if m and m.group(1) in INSTITUTION_KINDS:
        en, kk = INSTITUTION_KINDS[m.group(1)]
        return f"{en} No. {m.group(2)}", f"№{m.group(2)} {kk}"
    for prefix, (en, kk) in PREFIX_KINDS.items():
        if text.startswith(prefix + " "):
            rest = text[len(prefix) + 1:]
            rest = re.sub(r"^г\.\s*", "", rest)
            if rest in CITIES:
                c_en, c_kk = CITIES[rest]
                return f"{en}, {c_en}", f"{c_kk} {kk}"
            # «ЦОН Бостандыкского района» и т. п.
            return f"{en}, {translit(rest)}", f"{kk} ({rest})"
    if text in INSTITUTION_KINDS:
        return INSTITUTION_KINDS[text][0], INSTITUTION_KINDS[text][1].capitalize()
    note_miss("institution", ru)
    return translit(text), None


STREET_TYPES = {  # сокращение → (англ, каз)
    "ул.": ("St", "көш."), "улица": ("St", "көшесі"),
    "пр.": ("Ave", "даңғ."), "проспект": ("Ave", "даңғылы"), "пр-т": ("Ave", "даңғ."),
    "мкр.": ("Microdistrict", "ш/а"), "мкр": ("Microdistrict", "ш/а"),
    "пер.": ("Lane", "тұйық к."), "бул.": ("Blvd", "бул."),
}


def tr_address(ru):
    """«г. Алматы, ул. Сатпаева 30, кв. 5» → «30 Satpaeva St, apt 5, Almaty» / «Алматы қ., Сатпаева көш., 30, 5-пәтер»."""
    if ru is None:
        return None, None
    en_parts, kk_parts, city = [], [], None
    for part in [p.strip() for p in ru.split(",") if p.strip()]:
        m = re.match(r"^(г\.|город)\s*(.+)$", part)
        if m:
            city = tr_city(m.group(2))
            continue
        m = re.match(r"^(д\.|дом)\s*(.+)$", part)
        if m:
            en_parts.append(f"bldg {m.group(2)}"); kk_parts.append(f"{m.group(2)}-үй"); continue
        m = re.match(r"^(кв\.|квартира)\s*(.+)$", part)
        if m:
            en_parts.append(f"apt {m.group(2)}"); kk_parts.append(f"{m.group(2)}-пәтер"); continue
        m = re.match(r"^(\S+)\s+(.+?)(?:\s+(\d+[\w/-]*))?$", part)
        if m and m.group(1) in STREET_TYPES:
            st_en, st_kk = STREET_TYPES[m.group(1)]
            name, num = m.group(2), m.group(3)
            en_parts.append(f"{num + ' ' if num else ''}{translit(name)} {st_en}")
            kk_parts.append(f"{name} {st_kk}{', ' + num if num else ''}")
            continue
        en_parts.append(translit(part)); kk_parts.append(part)
    if city:
        en_parts.append(city[0])
        kk_parts.insert(0, f"{city[1] or city[0]} қ.")
    return ", ".join(en_parts), ", ".join(kk_parts)


def tr_name(ru):
    """ФИО: латиница для EN, по-казахски имена остаются как есть."""
    return (translit(ru) if ru else None), None


# ---------------------------------------------------------------------------
# Какие колонки переводить: таблица, ключ, колонка, функция, есть ли казахская версия
# ---------------------------------------------------------------------------
PLAN = [
    ("service", "service_id", "service_name", lambda v: tr_phrase(v, "service"), True),
    ("service", "service_id", "description", lambda v: tr_phrase(v, "description"), True),
    ("service", "service_id", "service_type", lambda v: tr_phrase(v, "service_type"), True),
    ("institution", "institution_id", "name", tr_institution, True),
    ("institution", "institution_id", "city", tr_city, True),
    ("institution", "institution_id", "address", tr_address, True),
    ("ministry", "ministry_id", "name", tr_ministry, True),
    ("ministry", "ministry_id", "minister_name", tr_name, False),
    ("official", "official_id", "full_name", tr_name, False),
    ("official", "official_id", "position", lambda v: tr_phrase(v, "position"), True),
    ("citizen", "citizen_id", "full_name", tr_name, False),
    ("citizen", "citizen_id", "address", tr_address, True),
    ("document", "document_id", "document_type", lambda v: tr_phrase(v, "document_type"), True),
]


def add_columns(cur):
    for table, _, col, _, has_kk in PLAN:
        cur.execute(f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col}_en TEXT')
        if has_kk:
            cur.execute(f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col}_kk TEXT')


def fill_translations(cur):
    updated = 0
    for table, pk, col, fn, has_kk in PLAN:
        cur.execute(f"SELECT {pk} AS id, {col} AS ru, {col}_en AS en"
                    f"{', ' + col + '_kk AS kk' if has_kk else ''} FROM {table}")
        for row in cur.fetchall():
            if row["ru"] is None:
                continue
            en, kk = fn(row["ru"])
            sets, params = [], []
            if en and (FORCE or not row["en"]):
                sets.append(f"{col}_en = %s"); params.append(en)
            if has_kk and kk and (FORCE or not row.get("kk")):
                sets.append(f"{col}_kk = %s"); params.append(kk)
            if sets:
                cur.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE {pk} = %s", params + [row["id"]])
                updated += 1
    return updated


# ---------------------------------------------------------------------------
# Новые учреждения (только если такого типа ещё нет) и новые услуги
# (ru, en, kk, описание ru/en/kk, тип ru/en/kk, стоимость)
# ---------------------------------------------------------------------------
NEW_INSTITUTIONS = [
    # type, name ru/en/kk, city, address ru/en/kk, phone, ministry (по русскому названию)
    ("court", "Специализированный межрайонный экономический суд",
     "Specialised Inter-district Economic Court", "Мамандандырылған ауданаралық экономикалық сот",
     "Алматы", "пр. Абая 52", "52 Abaya Ave", "Абая даңғ., 52", "+77272500101", None),
    ("court", "Районный суд №2", "District Court No. 2", "№2 аудандық сот",
     "Астана", "ул. Сыганак 12", "12 Syganak St", "Сығанақ көш., 12", "+77172700202", None),
    ("ministry_office", "Департамент юстиции", "Department of Justice", "Әділет департаменті",
     "Астана", "пр. Мангилик Ел 8", "8 Mangilik Yel Ave", "Мәңгілік Ел даңғ., 8", "+77172740303", "Министерство юстиции"),
    ("ministry_office", "Управление образования", "Department of Education", "Білім басқармасы",
     "Алматы", "ул. Толе би 61", "61 Tole bi St", "Төле би көш., 61", "+77272710404", "Министерство образования"),
]

NEW_SERVICES = {
    "tson": [
        ("Получение адресной справки", "Address certificate", "Мекенжай анықтамасын алу",
         "Справка о зарегистрированном месте жительства", "Certificate of registered residence", "Тіркелген тұрғылықты жері туралы анықтама",
         "Справки", "Certificates", "Анықтамалар", 0),
        ("Регистрация рождения ребёнка", "Birth registration", "Баланың тууын тіркеу",
         "Выдача свидетельства о рождении", "Issue of a birth certificate", "Туу туралы куәлік беру",
         "ЗАГС", "Civil registry", "АХАЖ", 0),
        ("Регистрация брака", "Marriage registration", "Некені тіркеу",
         "Государственная регистрация брака", "State registration of marriage", "Некені мемлекеттік тіркеу",
         "ЗАГС", "Civil registry", "АХАЖ", 3932),
        ("Выдача паспорта гражданина РК", "Issue of a passport", "ҚР азаматының паспортын беру",
         "Паспорт для выезда за рубеж", "Passport for travel abroad", "Шетелге шығуға арналған паспорт",
         "Документы", "Documents", "Құжаттар", 8000),
        ("Регистрация индивидуального предпринимателя", "Register as a sole trader", "Жеке кәсіпкер ретінде тіркелу",
         "Уведомление о начале деятельности ИП", "Notification of starting a business", "ЖК қызметін бастау туралы хабарлама",
         "Бизнес", "Business", "Бизнес", 0),
    ],
    "hospital": [
        ("Прикрепление к поликлинике", "Attach to a polyclinic", "Емханаға тіркелу",
         "Выбор поликлиники для первичной медицинской помощи", "Choose a polyclinic for primary care", "Алғашқы медициналық көмекке емхананы таңдау",
         "Медицинская", "Medical", "Медициналық", 0),
        ("Медицинская справка 086/у", "Medical certificate 086/u", "086/е медициналық анықтамасы",
         "Справка для учёбы и работы", "For study and employment", "Оқу мен жұмысқа арналған анықтама",
         "Медицинская", "Medical", "Медициналық", 3500),
        ("Вакцинация", "Vaccination", "Вакцинация",
         "Плановая и сезонная вакцинация", "Routine and seasonal vaccination", "Жоспарлы және маусымдық вакцинация",
         "Медицинская", "Medical", "Медициналық", 0),
        ("Запись на анализы", "Book laboratory tests", "Талдауларға жазылу",
         "Общий анализ крови и мочи по направлению врача", "Blood and urine tests with a doctor’s referral", "Дәрігер жолдамасы бойынша қан және несеп талдауы",
         "Медицинская", "Medical", "Медициналық", 0),
    ],
    "school": [
        ("Перевод в другую школу", "Transfer to another school", "Басқа мектепке ауысу",
         "Перевод ученика в течение учебного года", "Moving a student during the school year", "Оқу жылы ішінде оқушыны ауыстыру",
         "Образование", "Education", "Білім беру", 0),
        ("Справка с места учёбы", "Certificate of study", "Оқу орнынан анықтама",
         "Подтверждение обучения в школе", "Confirmation that a child attends the school", "Мектепте оқитынын растау",
         "Справки", "Certificates", "Анықтамалар", 0),
        ("Запись в кружки и секции", "Enrol in after-school clubs", "Үйірмелер мен секцияларға жазылу",
         "Бесплатные кружки при школе", "Free clubs at the school", "Мектептегі тегін үйірмелер",
         "Образование", "Education", "Білім беру", 0),
        ("Выдача дубликата аттестата", "Duplicate school leaving certificate", "Аттестат телнұсқасын беру",
         "При утере или повреждении аттестата", "If the certificate is lost or damaged", "Аттестат жоғалған немесе бүлінген жағдайда",
         "Документы", "Documents", "Құжаттар", 1000),
    ],
    "police": [
        ("Справка о несудимости", "Certificate of no criminal record", "Сотталмағандығы туралы анықтама",
         "Для трудоустройства, визы и усыновления", "For employment, visas and adoption", "Жұмысқа орналасу, виза және бала асырап алу үшін",
         "Справки", "Certificates", "Анықтамалар", 0),
        ("Заявление об утере документов", "Report lost documents", "Құжаттардың жоғалғаны туралы өтініш",
         "Утеря паспорта, удостоверения или прав", "Loss of a passport, ID card or driving licence", "Паспорттың, куәліктің немесе жүргізуші куәлігінің жоғалуы",
         "Правоохранительная", "Law enforcement", "Құқық қорғау", 0),
        ("Запись на экзамен на водительские права", "Book a driving test", "Жүргізуші куәлігіне емтиханға жазылу",
         "Теоретический и практический экзамен", "Theory and practical test", "Теориялық және практикалық емтихан",
         "Транспорт", "Transport", "Көлік", 2000),
        ("Справка о ДТП", "Road accident certificate", "Жол-көлік оқиғасы туралы анықтама",
         "Для страховой компании", "For the insurance company", "Сақтандыру компаниясы үшін",
         "Справки", "Certificates", "Анықтамалар", 0),
    ],
    "court": [
        ("Подача искового заявления", "File a statement of claim", "Талап арыз беру",
         "Электронная подача иска в суд", "Filing a claim with the court online", "Сотқа талап арызды электронды түрде беру",
         "Судебная", "Judicial", "Сот", 3932),
        ("Получение копии судебного акта", "Copy of a court decision", "Сот актісінің көшірмесін алу",
         "Заверенная копия решения или приговора", "Certified copy of a decision or sentence", "Шешімнің немесе үкімнің куәландырылған көшірмесі",
         "Судебная", "Judicial", "Сот", 0),
        ("Ознакомление с материалами дела", "Access case materials", "Іс материалдарымен танысу",
         "Для сторон по делу и их представителей", "For the parties and their representatives", "Іс тараптары мен олардың өкілдері үшін",
         "Судебная", "Judicial", "Сот", 0),
    ],
    "ministry_office": [
        ("Апостилирование документов", "Apostille of documents", "Құжаттарға апостиль қою",
         "Для использования документов за рубежом", "For using documents abroad", "Құжаттарды шетелде пайдалану үшін",
         "Юридическая", "Legal", "Заңдық", 2000),
        ("Регистрация юридического лица", "Register a legal entity", "Заңды тұлғаны тіркеу",
         "Государственная регистрация ТОО и АО", "State registration of LLPs and JSCs", "ЖШС және АҚ мемлекеттік тіркеу",
         "Бизнес", "Business", "Бизнес", 6000),
        ("Лицензия на образовательную деятельность", "Licence for educational activities", "Білім беру қызметіне лицензия",
         "Для школ, колледжей и учебных центров", "For schools, colleges and training centres", "Мектептер, колледждер және оқу орталықтары үшін",
         "Лицензирование", "Licensing", "Лицензиялау", 10000),
    ],
}


def add_institutions(cur):
    """Создаёт учреждения для судов и министерств, только если «своих» учреждений такого типа в базе нет."""
    added = 0
    for itype, ru, en, kk, city, addr, addr_en, addr_kk, phone, ministry in NEW_INSTITUTIONS:
        ours = [i[1] for i in NEW_INSTITUTIONS if i[0] == itype]
        cur.execute("SELECT 1 FROM institution WHERE type = %s AND NOT (name = ANY(%s)) LIMIT 1", (itype, ours))
        if cur.fetchone():
            continue  # в базе уже есть свои учреждения этого типа
        cur.execute("SELECT 1 FROM institution WHERE name = %s AND city = %s", (ru, city))
        if cur.fetchone():
            continue  # уже создано при прошлом запуске
        ministry_id = None
        if ministry:
            cur.execute("SELECT ministry_id FROM ministry WHERE name = %s", (ministry,))
            row = cur.fetchone()
            ministry_id = row["ministry_id"] if row else None
        c_en, c_kk = CITIES.get(city, (city, city))
        cur.execute("""
            INSERT INTO institution (name, type, address, city, phone, ministry_id,
                                     name_en, name_kk, city_en, city_kk, address_en, address_kk)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (ru, itype, addr, city, phone, ministry_id, en, kk, c_en, c_kk, addr_en, addr_kk))
        added += 1
    return added


def add_services(cur):
    added = 0
    for itype, services in NEW_SERVICES.items():
        # услуги получают первые (по номеру) учреждения этого типа — по одному на город
        cur.execute("""
            SELECT DISTINCT ON (city) institution_id
            FROM institution WHERE type = %s
            ORDER BY city, institution_id
        """, (itype,))
        institutions = [r["institution_id"] for r in cur.fetchall()]
        if not institutions:
            print(f"  ! Нет учреждений типа {itype} — услуги этой категории пропущены")
            continue
        for k, (ru, en, kk, d_ru, d_en, d_kk, t_ru, t_en, t_kk, fee) in enumerate(services):
            inst = institutions[k % len(institutions)]
            cur.execute("SELECT 1 FROM service WHERE service_name = %s AND institution_id = %s", (ru, inst))
            if cur.fetchone():
                continue
            cur.execute("""
                INSERT INTO service (service_name, service_type, fee, description, institution_id,
                                     service_name_en, service_name_kk, description_en, description_kk,
                                     service_type_en, service_type_kk)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (ru, t_ru, fee, d_ru, inst, en, kk, d_en, d_kk, t_en, t_kk))
            added += 1
    return added


def main():
    conn = psycopg2.connect(**DB_CONFIG)
    with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        print("1/4  Добавляю колонки для переводов…")
        add_columns(cur)
        print("2/4  Перевожу существующие данные…")
        n = fill_translations(cur)
        print(f"     обновлено записей: {n}")
        print("3/4  Добавляю учреждения для судов и министерств (если их нет)…")
        print(f"     добавлено учреждений: {add_institutions(cur)}")
        print("4/4  Добавляю новые услуги…")
        print(f"     добавлено услуг: {add_services(cur)}")
    conn.close()

    shown = {k: v for k, v in missed.items()}
    if shown:
        print("\nЭти значения переведены только транслитерацией (проверь или пришли их мне):")
        for kind, values in shown.items():
            print(f"  [{kind}] {len(values)}:")
            for v in sorted(values)[:40]:
                print(f"     - {v}")
            if len(values) > 40:
                print(f"     … и ещё {len(values) - 40}")
    print("\nГотово. Переводы видны в pgAdmin в колонках *_en и *_kk.")


if __name__ == "__main__":
    main()

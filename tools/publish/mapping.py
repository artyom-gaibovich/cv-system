#!/usr/bin/env python3
"""Маппинг канонического резюме (tools/resume/schema.json) в полезную нагрузку API hh.

Чистые функции без Playwright и сети: берут канонический словарь резюме (и уже
разрешённые идентификаторы справочников — роль, компания, город) и собирают тела
запросов hh по форме, снятой в разведке (см. `docs/integrations/hh/resume-api.md`).

Разрешение идентификаторов справочников (профессиональная роль, работодатель, город,
отрасль) выполняет клиент `hh_client.py` через живые suggest-эндпоинты — эти функции
получают уже готовые id и только раскладывают их по полям hh. Так маппинг остаётся
детерминированным и тестируемым без сети.

Границы достоверности: функции не выдумывают значения. Если поля в резюме нет —
соответствующее поле hh не заполняется (пустой список/`None`), а не подставляется
«правдоподобным» значением.
"""

from __future__ import annotations

from typing import Any

# --- Словари соответствий значений канона перечислениям hh ---------------------

# Формат работы: канон (свободный текст) → перечисление hh workFormats.
_WORK_FORMAT = {
    "удалённо": "REMOTE", "удаленно": "REMOTE", "remote": "REMOTE",
    "офис": "ON_SITE", "в офисе": "ON_SITE", "на месте": "ON_SITE", "on_site": "ON_SITE", "on-site": "ON_SITE",
    "гибрид": "HYBRID", "hybrid": "HYBRID",
}

# Тип занятости: канон → перечисление hh employmentForms (ResumeEmploymentForm).
# Подтверждён разведкой только FULL. Остальные константы (частичная/проектная/стажировка/
# волонтёрство) в разведке не сняты, а угадывание ломает весь блок jobinfo — «No enum constant
# ResumeEmploymentForm.PART» отклонял всё сохранение. По HHP-008 неизвестное отбрасываем, а не
# приближаем: маппим только FULL, пока остальные константы не подтверждены живым захватом.
_EMPLOYMENT = {
    "полная": "FULL", "полная занятость": "FULL", "full": "FULL",
}


def _norm(s: str) -> str:
    return (s or "").strip().lower()


def _match_codes(text: str, table: dict[str, str]) -> list[str]:
    """Коды hh, чьи ключи-словоформы встречаются в тексте (подстрочно), в порядке таблицы."""
    norm = _norm(text)
    out: list[str] = []
    for key, code in table.items():
        if key in norm and code not in out:
            out.append(code)
    return out


def map_work_formats(work_format: Any) -> list[str]:
    """Канонический work_format (строка, возможно через запятую) → список кодов hh.

    Совпадение подстрочное («удалённо, гибрид» → REMOTE, HYBRID). Неизвестные значения
    отбрасываются (не выдумываем). Пусто, если поля нет.
    """
    if not work_format:
        return []
    out: list[str] = []
    for chunk in str(work_format).replace("/", ",").split(","):
        for code in _match_codes(chunk, _WORK_FORMAT):
            if code not in out:
                out.append(code)
    return out


def map_employment_forms(employment_type: list[str] | None) -> list[str]:
    """Канонический employment_type[] → список кодов hh employmentForms (подстрочное совпадение).

    «проектная работа/разовое задание» → PROJECT, «полная занятость» → FULL и т.д.
    """
    out: list[str] = []
    for item in employment_type or []:
        for code in _match_codes(item, _EMPLOYMENT):
            if code not in out:
                out.append(code)
    return out


def to_hh_date(value: str | None) -> str | None:
    """Канонический период `YYYY-MM` / `present` / None → дата hh `YYYY-MM-01` / None.

    hh хранит даты опыта как первое число месяца; `present`/None = по настоящее время.
    """
    if not value or _norm(value) in ("present", "по настоящее время", "н.в.", "нв"):
        return None
    v = value.strip()
    # Уже полная дата
    if len(v) == 10 and v[4] == "-" and v[7] == "-":
        return v
    # Формат YYYY-MM
    if len(v) == 7 and v[4] == "-":
        return v + "-01"
    return v  # оставляем как есть — валидацию отдаём hh


# --- Сборка описания опыта из проектов -----------------------------------------

def _project_block(p: dict, *, idx: int, multi: bool) -> str:
    """Один проект: заголовок → «Вклад:» (абзацы) → «Технологии:» → «Подрядчик:».

    Блоки внутри проекта разделяются пустой строкой; достижения — абзацы без маркеров «—».
    """
    parts: list[str] = []
    prefix = f"{idx}) " if multi else ""
    name, desc = p.get("name"), p.get("description")
    if name and desc:
        parts.append(f"{prefix}{name} – {desc}")
    elif name:
        parts.append(f"{prefix}{name}")
    elif desc:
        parts.append(f"{prefix}{desc}")

    ach = [a.strip() for a in (p.get("achievements") or []) if a and a.strip()]
    if ach:
        parts.append("Вклад:\n" + "\n\n".join(ach))

    tech = [t for t in (p.get("technologies") or []) if t]
    if tech:
        parts.append("Технологии: " + ", ".join(tech))

    contractor = p.get("contractor")
    if contractor:
        parts.append("Подрядчик: " + contractor)

    return "\n\n".join(parts)


def build_experience_description(projects: list[dict]) -> str:
    """Свободный текст «о работе» из проектов места в формате hh.

    Структура (пустая строка = разделитель блоков; ничего не выдумываем, печатаем лишь то,
    что есть в проекте):

        Проекты:                     ← заголовок только при нескольких проектах
        1) <Название> – <описание>

        Вклад:
        <достижение 1>

        <достижение 2>

        Технологии: <через запятую>

        Подрядчик: <если есть>

        2) <следующий проект> …
    """
    real = [p for p in (projects or []) if p]
    if not real:
        return ""
    multi = len(real) > 1
    blocks = [_project_block(p, idx=i, multi=multi) for i, p in enumerate(real, 1)]
    body = "\n\n".join(b for b in blocks if b)
    return ("Проекты:\n" + body) if multi else body


# --- Сборка тел запросов hh -----------------------------------------------------

def build_about(resume: dict) -> dict:
    """Блок «О себе» → тело partial-edit. Внимание: поле hh называется `skills`.

    Источник — about.summary (при наличии — плюс about.motivation отдельным абзацем).
    """
    about = resume.get("about") or {}
    parts = [about.get("summary"), about.get("motivation")]
    text = "\n\n".join([p.strip() for p in parts if p and p.strip()])
    return {"skills": [text] if text else []}


def build_jobinfo(resume: dict, *, professional_role_id: int | None) -> dict:
    """Экран «должность/формат работы» → тело partial-edit `/applicant/resume/edit`."""
    dp = resume.get("desired_position") or {}
    salary = dp.get("salary") or {}
    body: dict[str, Any] = {
        "title": [dp["title"]] if dp.get("title") else [],
        "workFormats": map_work_formats(dp.get("work_format")),
        "employmentForms": map_employment_forms(dp.get("employment_type")),
        "travelTime": ["any"],
        "businessTripReadiness": ["ready"] if _truthy(resume.get("personal", {}).get("business_trips")) else ["never"],
        "salary": [salary["amount"]] if salary.get("amount") else [],
    }
    if professional_role_id is not None:
        body["professionalRole"] = [professional_role_id]
    return body


def build_visibility() -> dict:
    """Видимость «всем работодателям» → тело partial-edit (аналог публикации)."""
    return {"accessType": ["clients"], "setkaAccess": ["everyone"], "hiddenFields": [], "autoHideTime": None}


def build_photo(resume_hash: str, photo_id: int) -> dict:
    """Прикрепление уже загруженного фото по id → тело `resume/update_resumes`."""
    return {"items": [{"resumeHash": resume_hash, "photo": [photo_id]}]}


def build_experience_entry(exp: dict, *, resume_hash: str, company: dict | None,
                           existing_id: int | None = None) -> dict:
    """Одна запись `profile.experience[]` из канонического опыта.

    `company` — результат разрешения работодателя через справочник hh
    (`hh_client.resolve_company`) или None при ручном вводе. `resume_hash` кладётся в
    `resumes`, привязывая опыт к текущему резюме. `existing_id` — id существующей записи
    опыта (если правим), иначе новая запись без id.
    """
    period = exp.get("period") or {}
    entry: dict[str, Any] = {
        "position": exp.get("position"),
        "startDate": to_hh_date(period.get("start")),
        "endDate": to_hh_date(period.get("end")),
        "description": build_experience_description(exp.get("projects") or []),
        "resumes": [{"hash": resume_hash}],
    }
    if existing_id is not None:
        entry["id"] = existing_id
    if company:
        # Компания из справочника работодателей (подсвеченная): привязка к работодателю.
        entry.update({
            "companyId": company.get("id"),
            "employerId": company.get("id"),
            "companyName": company.get("text") or exp.get("company"),
            "companyUrl": company.get("url"),
            "companyState": "APPROVED",
            "companyAreaId": company.get("area_id"),
            "companyIndustryId": company.get("industry_id"),
            "companyIndustries": [i.get("id") for i in (company.get("industries") or []) if i.get("id")],
        })
    else:
        # Ручной ввод: только название, без привязки к работодателю справочника.
        entry.update({"companyId": None, "employerId": None, "companyName": exp.get("company"),
                      "companyState": None})
    return entry


# --- Сборка тел мастера создания (resume/create + resume/update по экранам) ----

_GENDER = {"мужчина": "male", "мужской": "male", "муж": "male", "male": "male",
           "женщина": "female", "женский": "female", "жен": "female", "female": "female"}

# Справочные id, снятые разведкой. Общий резолвер (город/страна → id) — через suggest
# hh; здесь seed под подтверждённые значения, чтобы не гадать (HHP-005/HHP-008).
_AREA_ID = {"москва": "1", "санкт-петербург": "2"}
_COUNTRY_ID = {"россия": "113", "russia": "113"}


def split_name(full_name: str) -> tuple[str, str, str]:
    """ФИО «Фамилия Имя Отчество» → (lastName, firstName, middleName)."""
    parts = (full_name or "").split()
    last = parts[0] if parts else ""
    first = parts[1] if len(parts) > 1 else ""
    middle = " ".join(parts[2:]) if len(parts) > 2 else ""
    return last, first, middle


def area_id(city: str | None) -> str | None:
    return _AREA_ID.get(_norm(city)) if city else None


def country_id(country: str | None) -> str | None:
    return _COUNTRY_ID.get(_norm(country)) if country else None


def build_create(resume: dict, *, professional_role_id: int | None) -> dict:
    """Тело resume/create: роль + заголовок (стартовый экран мастера)."""
    dp = resume.get("desired_position") or {}
    role = [str(professional_role_id)] if professional_role_id is not None else []
    return {"resume": {"professionalRole": role, "title": [dp["title"]] if dp.get("title") else []},
            "profile": {}, "currentScreenId": "professional_role",
            "entryPoint": None, "additionalProperties": {"anyJob": False}}


def build_common(resume: dict) -> dict:
    """Тело update экрана common: личные данные (profile.*) + телефон (resume.phone)."""
    p = resume.get("personal") or {}
    last, first, middle = split_name(p.get("full_name", ""))
    loc = p.get("location") or {}
    prof: dict[str, Any] = {
        "lastName": [last] if last else [], "firstName": [first] if first else [],
        "middleName": [middle] if middle else [],
        "gender": [_GENDER[_norm(p["gender"])]] if _GENDER.get(_norm(p.get("gender"))) else [],
        "birthday": [p["birth_date"]] if p.get("birth_date") else [],
        "area": [area_id(loc.get("city"))] if area_id(loc.get("city")) else [],
        "citizenship": [country_id(p.get("citizenship"))] if country_id(p.get("citizenship")) else [],
        "workTicket": [country_id(p.get("work_permit"))] if country_id(p.get("work_permit")) else [],
    }
    res: dict[str, Any] = {}
    phone = (p.get("contacts") or {}).get("phone")
    if phone:
        res["phone"] = [{"type": "cell", "formatted": phone}]
    return {"currentScreenId": "common", "resume": res, "profile": prof}


def build_keyskills(resume: dict) -> dict:
    """Тело update экрана keyskills: ключевые навыки из skills.professional."""
    skills = [s for s in ((resume.get("skills") or {}).get("professional") or []) if s]
    return {"currentScreenId": "keyskills", "resume": {"keySkills": skills}, "profile": {}}


# Уровень навыка hh: 10 = «Продвинутый» (подтверждено skillsWithLevels[].level.internal_id=advanced).
SKILL_LEVEL_ADVANCED = 10


def advanced_skill_ids(keyskills_response: dict) -> list[int]:
    """Из ответа сохранения keySkills достаёт id распознанных навыков (`resume.advancedKeySkills`).

    hh на сохранение keySkills возвращает навыки с присвоенными id — они и нужны, чтобы
    проставить уровни (skill_levels принимает skill_id, а не имя).
    """
    body = keyskills_response.get("body") if isinstance(keyskills_response, dict) else None
    arr = (body or {}).get("resume", {}).get("advancedKeySkills") or [] if isinstance(body, dict) else []
    return [s["id"] for s in arr if isinstance(s, dict) and s.get("id")]


def build_skill_levels(skill_ids: list[int], *, level_id: int = SKILL_LEVEL_ADVANCED) -> dict:
    """Тело update экрана skill_levels: проставить уровень (по умолчанию продвинутый) навыкам."""
    return {"currentScreenId": "skill_levels", "resume": {}, "profile": {},
            "userSkillLevels": [{"category": "SKILL", "level_id": level_id, "skill_id": sid}
                                for sid in skill_ids]}


def build_education(resume: dict) -> dict:
    """Тело экрана `educations` (resume/update) — образование в create-мастере.

    Образование — сущность уровня профиля, привязывается к резюме массивом `resumes:[{hash}]`
    (как опыт); отправка через экран `educations` в resume/update закрывает шаг мастера, тогда
    как `profile/update` только пишет в профиль, не завершая экран (мастер зависает на educations).
    hh требует у записи `name` и `year` (иначе CONDITION/REQUIRED). Год не выдумываем (HHP-001):
    записи без названия или года пропускаем. `resumes` проставляется при отправке (нужен hash).
    """
    primary = []
    for e in resume.get("education") or []:
        if not e.get("institution") or not e.get("graduation_year"):
            continue
        lvl = _norm(e.get("level"))
        primary.append({
            "name": e.get("institution"),
            "result": e.get("specialty"),
            "year": e.get("graduation_year"),
            "organization": None, "facultyId": None, "specialtyId": None, "universityId": None,
            "educationLevel": "higher" if "высш" in lvl else (e.get("level") or None),
            "resumes": [],
        })
    return {"currentScreenId": "educations", "resume": {},
            "profile": {"primaryEducation": primary, "elementaryEducation": []}}


def _truthy(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return _norm(v) in ("да", "готов", "готова", "yes", "true", "1")
    return bool(v)

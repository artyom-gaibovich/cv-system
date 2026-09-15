#!/usr/bin/env python3
"""Сборка Markdown-резюме из резюме-JSON.

Читает файл резюме в формате JSON (структура — `tools/resume/schema.json`)
и собирает человекочитаемый Markdown. Пустые и незаполненные поля
пропускаются, поэтому необязательные разделы (зарплата, формат работы,
время в пути) не засоряют результат.

Использование:
    python3 tools/resume/render_md.py <resume.json> [-o <out.md>]

Без -o результат пишется рядом с входным файлом с расширением .md.
"""

import argparse
import json
import os
import sys

MONTHS_RU = [
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
]


def is_filled(value):
    return value not in (None, "", [], {})


def format_month(value):
    """YYYY-MM -> 'месяц YYYY'; 'present' -> 'по настоящее время'."""
    if value == "present":
        return "по настоящее время"
    text = str(value)
    if len(text) == 7 and text[4] == "-":
        year, month = text.split("-")
        try:
            return f"{MONTHS_RU[int(month) - 1]} {year}"
        except (ValueError, IndexError):
            return text
    return text


def format_period(period):
    period = period or {}
    start = period.get("start")
    end = period.get("end")
    parts = []
    if is_filled(start):
        parts.append(format_month(start))
    if is_filled(end):
        parts.append(format_month(end))
    elif is_filled(start):
        parts.append("по настоящее время")
    line = " — ".join(parts) if parts else ""
    duration = period.get("duration_months")
    if is_filled(duration):
        line += f" ({duration} мес.)"
    return line


def render(data):
    lines = []
    personal = data.get("personal") or {}
    desired = data.get("desired_position") or {}

    lines.append(f"# {personal.get('full_name') or 'Резюме'}")
    lines.append("")
    if is_filled(desired.get("title")):
        lines.append(f"**{desired['title']}**")
        lines.append("")

    # Личные данные
    personal_lines = []
    contacts = personal.get("contacts") or {}
    location = personal.get("location") or {}
    contact_items = [contacts.get("phone"), contacts.get("email"), contacts.get("telegram")]
    contact_items += list(contacts.get("other") or [])
    contact_items = [c for c in contact_items if is_filled(c)]
    if contact_items:
        personal_lines.append(f"- Контакты: {', '.join(contact_items)}")
    where = [p for p in (location.get("city"), location.get("metro")) if is_filled(p)]
    if where:
        personal_lines.append(f"- Проживание: {', '.join(where)}")
    demography = []
    if is_filled(personal.get("gender")):
        demography.append(str(personal["gender"]))
    if is_filled(personal.get("age")):
        demography.append(f"{personal['age']} лет")
    if is_filled(personal.get("birth_date")):
        demography.append(f"род. {personal['birth_date']}")
    if demography:
        personal_lines.append(f"- {', '.join(demography)}")
    if is_filled(personal.get("citizenship")):
        personal_lines.append(f"- Гражданство: {personal['citizenship']}")
    if is_filled(personal.get("work_permit")):
        personal_lines.append(f"- Разрешение на работу: {personal['work_permit']}")
    if is_filled(personal.get("relocation")):
        personal_lines.append(f"- Готовность к переезду: {personal['relocation']}")
    if is_filled(personal.get("business_trips")):
        personal_lines.append(f"- Командировки: {personal['business_trips']}")
    if personal_lines:
        lines.append("## Личные данные")
        lines.append("")
        lines.extend(personal_lines)
        lines.append("")

    # Желаемая должность
    desired_lines = []
    if is_filled(desired.get("specializations")):
        desired_lines.append(f"- Специализации: {', '.join(desired['specializations'])}")
    if is_filled(desired.get("employment_type")):
        desired_lines.append(f"- Тип занятости: {', '.join(desired['employment_type'])}")
    if is_filled(desired.get("work_format")):
        desired_lines.append(f"- Формат работы: {desired['work_format']}")
    if is_filled(desired.get("commute_time")):
        desired_lines.append(f"- Время в пути: {desired['commute_time']}")
    salary = desired.get("salary") or {}
    if is_filled(salary.get("amount")):
        currency = salary.get("currency") or ""
        desired_lines.append(f"- Зарплатные ожидания: {salary['amount']} {currency}".rstrip())
    if desired_lines:
        lines.append("## Желаемая должность")
        lines.append("")
        lines.extend(desired_lines)
        lines.append("")

    # Опыт работы
    experience = data.get("experience") or []
    if experience:
        lines.append("## Опыт работы")
        lines.append("")
        for exp in experience:
            exp = exp or {}
            header = exp.get("position") or "Должность не указана"
            company = exp.get("company")
            if is_filled(company):
                header += f" — {company}"
            lines.append(f"### {header}")
            lines.append("")
            meta = []
            period = format_period(exp.get("period"))
            if period:
                meta.append(period)
            if is_filled(exp.get("industry")):
                meta.append(f"сфера: {exp['industry']}")
            if meta:
                lines.append(f"*{' · '.join(meta)}*")
                lines.append("")
            projects = exp.get("projects") or []
            single_unnamed = len(projects) == 1 and not is_filled((projects[0] or {}).get("name"))
            for project in projects:
                project = project or {}
                # Название проекта — подзаголовок; для единственного безымянного проекта
                # заголовок не выводим, чтобы не плодить пустую иерархию.
                if is_filled(project.get("name")) and not single_unnamed:
                    lines.append(f"#### {project['name']}")
                    lines.append("")
                if is_filled(project.get("description")):
                    lines.append(project["description"])
                    lines.append("")
                achievements = project.get("achievements") or []
                if achievements:
                    lines.append("Ключевые достижения:")
                    lines.append("")
                    for item in achievements:
                        lines.append(f"- {item}")
                    lines.append("")
                if is_filled(project.get("technologies")):
                    lines.append(f"Технологии: {', '.join(project['technologies'])}")
                    lines.append("")
                if is_filled(project.get("contractor")):
                    lines.append(f"*Подрядчик: {project['contractor']}*")
                    lines.append("")

    # Образование
    education = data.get("education") or []
    education = [e for e in education if e and any(is_filled(v) for v in e.values())]
    if education:
        lines.append("## Образование")
        lines.append("")
        for edu in education:
            parts = [edu.get("institution"), edu.get("specialty"), edu.get("level")]
            parts = [p for p in parts if is_filled(p)]
            year = edu.get("graduation_year")
            suffix = f" ({year})" if is_filled(year) else ""
            lines.append(f"- {', '.join(parts)}{suffix}" if parts else f"- Год окончания: {year}")
        lines.append("")

    # Навыки
    skills = data.get("skills") or {}
    skills_lines = []
    if is_filled(skills.get("professional")):
        skills_lines.append(f"- Профессиональные навыки: {', '.join(skills['professional'])}")
    # skills.target_keywords в тело резюме не выводится: это поле каналом 1 не заполняется,
    # ключевики ниши размещает канал 2 в тексте опыта (achievements/summary/technologies).
    languages = skills.get("languages") or []
    lang_items = []
    for lang in languages:
        lang = lang or {}
        name = lang.get("language")
        level = lang.get("level")
        if is_filled(name) and is_filled(level):
            lang_items.append(f"{name} — {level}")
        elif is_filled(name):
            lang_items.append(str(name))
    if lang_items:
        skills_lines.append(f"- Знание языков: {', '.join(lang_items)}")
    if skills_lines:
        lines.append("## Навыки")
        lines.append("")
        lines.extend(skills_lines)
        lines.append("")

    # Обо мне
    about = data.get("about") or {}
    about_blocks = [about.get("summary"), about.get("motivation"), about.get("extra_contacts")]
    about_blocks = [b for b in about_blocks if is_filled(b)]
    if about_blocks:
        lines.append("## Обо мне")
        lines.append("")
        for block in about_blocks:
            lines.append(block)
            lines.append("")

    text = "\n".join(lines).rstrip() + "\n"
    return text


def main(argv=None):
    parser = argparse.ArgumentParser(description="Сборка Markdown-резюме из резюме-JSON")
    parser.add_argument("path", help="Путь к файлу резюме в формате JSON")
    parser.add_argument("-o", "--output", help="Путь к результату .md (по умолчанию рядом со входом)")
    args = parser.parse_args(argv)

    try:
        with open(args.path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        print(f"Файл не найден: {args.path}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as error:
        print(f"Некорректный JSON: {error}", file=sys.stderr)
        return 2

    output = args.output or os.path.splitext(args.path)[0] + ".md"
    with open(output, "w", encoding="utf-8") as handle:
        handle.write(render(data))
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())

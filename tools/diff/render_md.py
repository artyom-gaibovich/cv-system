#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Рендер diff-отчёта адаптации резюме (выход tools/diff/diff.py) в человекочитаемый
Markdown «что было → что стало». Источник истины — JSON-отчёт; здесь только сборка
представления для просмотра глазами.

Чистый Python 3, без внешних зависимостей.

Пример:
    python3 tools/diff/render_md.py output/diff/Diff..._resume_slug.json \
        -o output/diff/Diff..._resume_slug.md
"""

import argparse
import json
import os
import sys


def load_report(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        sys.exit(f"Ошибка: файл не найден: {path}")
    except (json.JSONDecodeError, OSError) as err:
        sys.exit(f"Ошибка: не удалось прочитать JSON {path}: {err}")


def origin_mark(origin):
    return "covered" if origin == "covered" else "**manual**"


def render_keys_added(items):
    """Список добавленных ключей с пометкой covered/manual."""
    return [f"- `{it['key']}` — {origin_mark(it['origin'])}" for it in items]


def render(report):
    meta = report.get("meta") or {}
    summary = report.get("summary") or {}
    lines = []

    lines.append("# Diff-отчёт адаптации резюме")
    lines.append("")
    lines.append("Что изменила адаптация в базовом резюме: «что было → что стало» "
                 "по навыкам, стеку проектов и формулировкам.")
    lines.append("")
    lines.append("---")
    lines.append("")

    # Источники
    lines.append("## Источники")
    lines.append("")
    lines.append(f"- Базовое резюме: `{meta.get('base')}`")
    lines.append(f"- Адаптированное: `{meta.get('adapted')}`")
    if meta.get("plan"):
        lines.append(f"- План адаптации: `{meta.get('plan')}`")
    else:
        lines.append("- План адаптации: не передан — ключи не размечены covered/manual")
    lines.append(f"- Собрано: {meta.get('generated_at')}")
    lines.append("")

    # Сводка
    lines.append("## Сводка")
    lines.append("")
    lines.append("| Показатель | Значение |")
    lines.append("|------------|----------|")
    lines.append(f"| Навыки добавлено / убрано | +{summary.get('professional_added', 0)} / -{summary.get('professional_removed', 0)} |")
    lines.append(f"| Ключевые слова добавлено / убрано | +{summary.get('target_keywords_added', 0)} / -{summary.get('target_keywords_removed', 0)} |")
    lines.append(f"| Технологий добавлено в стек | +{summary.get('technologies_added', 0)} |")
    lines.append(f"| Достижений переформулировано | {summary.get('achievements_changed', 0)} |")
    lines.append(f"| Блоков «о себе» изменено | {summary.get('about_changed', 0)} |")
    lines.append(f"| Утечка gap-ключей | {summary.get('gap_leaks', 0)} |")
    lines.append(f"| Предупреждений | {summary.get('warnings', 0)} |")
    lines.append("")

    # Предупреждения — сразу после сводки, чтобы не потерялись
    warnings = report.get("warnings") or []
    if warnings:
        lines.append("## Предупреждения")
        lines.append("")
        for w in warnings:
            lines.append(f"> **Внимание:** {w}")
        lines.append("")

    # Навыки
    skills = report.get("skills") or {}
    lines.append("## Навыки")
    lines.append("")

    lines.append("### Список навыков (professional)")
    lines.append("")
    added = render_keys_added(skills.get("professional_added") or [])
    removed = skills.get("professional_removed") or []
    if added:
        lines.append("Добавлено:")
        lines.append("")
        lines.extend(added)
        lines.append("")
    if removed:
        lines.append("Убрано:")
        lines.append("")
        lines.extend(f"- `{k}`" for k in removed)
        lines.append("")
    if not added and not removed:
        lines.append("Без изменений.")
        lines.append("")

    lines.append("### Ключевые слова (target_keywords)")
    lines.append("")
    added = render_keys_added(skills.get("target_keywords_added") or [])
    removed = skills.get("target_keywords_removed") or []
    if added:
        lines.append("Добавлено:")
        lines.append("")
        lines.extend(added)
        lines.append("")
    if removed:
        lines.append("Убрано:")
        lines.append("")
        lines.extend(f"- `{k}`" for k in removed)
        lines.append("")
    if not added and not removed:
        lines.append("Без изменений.")
        lines.append("")

    # Опыт
    experience = report.get("experience") or []
    lines.append("## Опыт: стек и формулировки")
    lines.append("")
    if not experience:
        lines.append("Записи опыта не изменены.")
        lines.append("")
    for entry in experience:
        title = entry.get("company") or "—"
        pos = entry.get("position")
        start = entry.get("period_start")
        head = f"### {title}"
        if pos:
            head += f" — {pos}"
        if start:
            head += f" ({start})"
        lines.append(head)
        lines.append("")

        for project in entry.get("projects") or []:
            pname = project.get("project")
            if pname:
                lines.append(f"#### Проект: {pname}")
                lines.append("")

            tech_added = project.get("technologies_added") or []
            tech_removed = project.get("technologies_removed") or []
            if tech_added:
                lines.append("Стек добавлен:")
                lines.append("")
                lines.extend(render_keys_added(tech_added))
                lines.append("")
            if tech_removed:
                lines.append("Стек убран:")
                lines.append("")
                lines.extend(f"- `{k}`" for k in tech_removed)
                lines.append("")

            for pair in project.get("achievements_changed") or []:
                lines.append("Формулировка переписана:")
                lines.append("")
                lines.append(f"- Было: {pair.get('before')}")
                lines.append(f"- Стало: {pair.get('after')}")
                lines.append("")
            for a in project.get("achievements_added") or []:
                lines.append(f"- Добавлено достижение: {a}")
            for r in project.get("achievements_removed") or []:
                lines.append(f"- Убрано достижение: {r}")
            if (project.get("achievements_added") or project.get("achievements_removed")):
                lines.append("")

    # О себе
    about = report.get("about") or {}
    if about:
        lines.append("## О себе")
        lines.append("")
        labels = {"summary": "Саммари (summary)", "motivation": "Мотивация (motivation)"}
        for field, pair in about.items():
            lines.append(f"### {labels.get(field, field)}")
            lines.append("")
            lines.append(f"- Было: {pair.get('before')}")
            lines.append(f"- Стало: {pair.get('after')}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Рендер diff-отчёта адаптации резюме в Markdown.")
    ap.add_argument("report", help="Путь к JSON-отчёту (выход tools/diff/diff.py).")
    ap.add_argument("-o", "--output", help="Куда сохранить Markdown (по умолчанию рядом с JSON).")
    args = ap.parse_args(argv)

    report = load_report(args.report)
    md = render(report)

    out = args.output or (os.path.splitext(args.report)[0] + ".md")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(md)

    print(f"Markdown diff-отчёта собран: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

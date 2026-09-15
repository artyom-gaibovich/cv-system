#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Движок diff-отчёта адаптации резюме: детерминированно сравнивает базовое резюме
и адаптированное («что было → что стало») по каноническим полям структуры
tools/resume/schema.json и выдаёт отчёт-JSON.

Переиспользуется обоими навыками адаптации — нишевым (UC-001, resume-adapt-niche)
и точечным (UC-002, resume-adapt-point): оба на шаге ревью собирают одинаковый
отчёт «до/после», чтобы соискатель видел, что именно адаптация изменила.

Сравниваются только мутируемые адаптацией каналы:
  - список навыков          skills.professional, skills.target_keywords;
  - стек проектов           experience[].projects[].technologies;
  - формулировки            experience[].projects[].achievements, about.summary/motivation.
Записи опыта матчатся по (company, period.start), проекты внутри записи —
позиционно по индексу (адаптация переписывает пункт на месте, не меняя состав
проектов). Расхождение фактов (company/period/position, состав и названия
проектов) выносится в warnings как сигнал нарушения «факты неизменны».

Если передан план адаптации (--plan), каждый добавленный ключ размечается:
  - covered — присутствовал в плане (channel1_skills ∪ channel2_terms);
  - manual  — добавлен вручную, вне плана;
а совпадение добавленного ключа с gap-термином плана поднимает warning
gap_leak — нарушение evidence-гейта (gap в резюме инжектироваться не должен).

Чистый Python 3, без внешних зависимостей.

Пример:
    python3 tools/diff/diff.py \
        --base output/resumes/Version..._resume_slug.json \
        --adapted output/resumes/Version..._resume_slug.json \
        --plan output/adapt/Plan..._resume_slug.json
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

TOKEN_RE = re.compile(r"[a-zа-яё0-9+#/.]+", re.IGNORECASE)


def normalize(text):
    return (text or "").strip().lower()


def tokenize(text):
    return [t for t in TOKEN_RE.findall(normalize(text)) if t]


def load_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        sys.exit(f"Ошибка: файл не найден: {path}")
    except (json.JSONDecodeError, OSError) as err:
        sys.exit(f"Ошибка: не удалось прочитать JSON {path}: {err}")


# --- Диффы списков ключей -------------------------------------------------

def list_diff(base_list, adapted_list):
    """Возвращает (added, removed) по нормализованному ключу, сохраняя исходное
    написание. Порядок — как во входных списках."""
    base_norm = {normalize(x): x for x in (base_list or [])}
    adapted_norm = {normalize(x): x for x in (adapted_list or [])}
    added = [adapted_norm[k] for k in adapted_norm if k not in base_norm]
    removed = [base_norm[k] for k in base_norm if k not in adapted_norm]
    return added, removed


def align_achievements(base_list, adapted_list):
    """Позиционное сопоставление формулировок: адаптация переписывает пункт
    на месте. Возвращает (changed, added, removed), где changed — пары было→стало."""
    base_list = base_list or []
    adapted_list = adapted_list or []
    changed = []
    common = min(len(base_list), len(adapted_list))
    for i in range(common):
        if normalize(base_list[i]) != normalize(adapted_list[i]):
            changed.append({"before": base_list[i], "after": adapted_list[i]})
    added = list(adapted_list[common:])
    removed = list(base_list[common:])
    return changed, added, removed


# --- Разметка по плану ----------------------------------------------------

def plan_key_index(plan):
    """Собирает множества нормализованных ключей плана: planned (channel1 ∪
    channel2) и gap. Термины плана — записи с полем term."""
    def terms(items):
        out = set()
        for it in items or []:
            term = it.get("term") if isinstance(it, dict) else it
            if term:
                out.add(normalize(term))
        return out

    planned = terms(plan.get("channel1_skills")) | terms(plan.get("channel2_terms"))
    gap = terms(plan.get("gap"))
    return planned, gap


def key_matches(key, term_set):
    """Ключ совпадает с термином множества по нормализованному равенству,
    подстроке или полному покрытию токенов. Мягкое сопоставление: «Apache Kafka»
    матчит план-термин «kafka»."""
    nk = normalize(key)
    if not nk:
        return False
    if nk in term_set:
        return True
    ktoks = set(tokenize(key))
    for term in term_set:
        if term and (term in nk or nk in term):
            return True
        ttoks = set(tokenize(term))
        if ttoks and ttoks <= ktoks:
            return True
    return False


def label_added(keys, planned, gap):
    """Размечает добавленные ключи covered/manual и ловит gap-утечку."""
    labeled, gap_leak = [], []
    for key in keys:
        covered = key_matches(key, planned)
        labeled.append({"key": key, "origin": "covered" if covered else "manual"})
        if key_matches(key, gap):
            gap_leak.append(key)
    return labeled, gap_leak


# --- Сборка отчёта --------------------------------------------------------

def exp_key(entry):
    period = entry.get("period") or {}
    return (normalize(entry.get("company")), normalize(period.get("start")))


def diff_projects(base_projects, adapted_projects, label, planned, gap):
    """Диффит проекты записи опыта позиционно по индексу. Возвращает
    (proj_entries, warnings, gap_leak): каналы стека и формулировок — на проект."""
    base_projects = base_projects or []
    adapted_projects = adapted_projects or []
    proj_entries, warnings, gap_leak = [], [], []

    if len(base_projects) != len(adapted_projects):
        warnings.append(
            f"«{label}»: изменилось число проектов "
            f"({len(base_projects)} → {len(adapted_projects)}) — проверить факты")

    for pi in range(min(len(base_projects), len(adapted_projects))):
        bp = base_projects[pi] or {}
        ap = adapted_projects[pi] or {}

        if normalize(bp.get("name")) != normalize(ap.get("name")):
            warnings.append(
                f"«{label}»: изменено название проекта (факт): "
                f"«{bp.get('name')}» → «{ap.get('name')}»")

        tech_added, tech_removed = list_diff(bp.get("technologies"), ap.get("technologies"))
        ach_changed, ach_added, ach_removed = align_achievements(
            bp.get("achievements"), ap.get("achievements"))

        tech_labeled, tech_leak = label_added(tech_added, planned, gap)
        gap_leak.extend(tech_leak)

        if tech_added or tech_removed or ach_changed or ach_added or ach_removed:
            proj_entries.append({
                "project": ap.get("name"),
                "technologies_added": tech_labeled,
                "technologies_removed": tech_removed,
                "achievements_changed": ach_changed,
                "achievements_added": ach_added,
                "achievements_removed": ach_removed,
            })

    return proj_entries, warnings, gap_leak


def diff_experience(base_exp, adapted_exp, planned, gap):
    """Матчит записи опыта по (company, period.start), проекты — позиционно."""
    base_by = {exp_key(e): e for e in (base_exp or [])}
    adapted_by = {exp_key(e): e for e in (adapted_exp or [])}

    entries, warnings, gap_leak = [], [], []

    for key, a in adapted_by.items():
        label = a.get("company") or "—"
        period = a.get("period") or {}
        if key not in base_by:
            warnings.append(f"Запись опыта добавлена целиком: «{label}» ({period.get('start')}) — проверить факты")
            continue
        b = base_by[key]

        if normalize(b.get("position")) != normalize(a.get("position")):
            warnings.append(
                f"«{label}»: изменена должность (факт): «{b.get('position')}» → «{a.get('position')}»")

        proj_entries, proj_warnings, proj_leak = diff_projects(
            b.get("projects"), a.get("projects"), label, planned, gap)
        warnings.extend(proj_warnings)
        gap_leak.extend(proj_leak)

        if proj_entries:
            entries.append({
                "company": a.get("company"),
                "position": a.get("position"),
                "period_start": period.get("start"),
                "projects": proj_entries,
            })

    for key, b in base_by.items():
        if key not in adapted_by:
            period = b.get("period") or {}
            warnings.append(
                f"Запись опыта удалена: «{b.get('company')}» ({period.get('start')}) — проверить факты")

    return entries, warnings, gap_leak


def diff_about(base_about, adapted_about):
    base_about = base_about or {}
    adapted_about = adapted_about or {}
    out = {}
    for field in ("summary", "motivation"):
        before, after = base_about.get(field), adapted_about.get(field)
        if normalize(before) != normalize(after):
            out[field] = {"before": before, "after": after}
    return out


def build_report(base, adapted, plan, base_path, adapted_path, plan_path):
    planned, gap = plan_key_index(plan) if plan else (set(), set())

    base_skills = base.get("skills") or {}
    adapted_skills = adapted.get("skills") or {}

    prof_added, prof_removed = list_diff(
        base_skills.get("professional"), adapted_skills.get("professional"))
    kw_added, kw_removed = list_diff(
        base_skills.get("target_keywords"), adapted_skills.get("target_keywords"))

    prof_labeled, prof_leak = label_added(prof_added, planned, gap)
    kw_labeled, kw_leak = label_added(kw_added, planned, gap)

    exp_entries, exp_warnings, exp_leak = diff_experience(
        base.get("experience"), adapted.get("experience"), planned, gap)

    about = diff_about(base.get("about"), adapted.get("about"))

    gap_leak = sorted(set(prof_leak) | set(kw_leak) | set(exp_leak), key=normalize)
    warnings = list(exp_warnings)
    if gap_leak:
        warnings.append(
            "Нарушение evidence-гейта: в резюме попали gap-ключи (не подтверждены опытом): "
            + ", ".join(gap_leak))

    tech_added_total = sum(
        len(p["technologies_added"]) for e in exp_entries for p in e["projects"])
    ach_changed_total = sum(
        len(p["achievements_changed"]) for e in exp_entries for p in e["projects"])

    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "base": os.path.abspath(base_path),
            "adapted": os.path.abspath(adapted_path),
            "plan": os.path.abspath(plan_path) if plan_path else None,
        },
        "summary": {
            "professional_added": len(prof_added),
            "professional_removed": len(prof_removed),
            "target_keywords_added": len(kw_added),
            "target_keywords_removed": len(kw_removed),
            "technologies_added": tech_added_total,
            "achievements_changed": ach_changed_total,
            "about_changed": len(about),
            "gap_leaks": len(gap_leak),
            "warnings": len(warnings),
        },
        "skills": {
            "professional_added": prof_labeled,
            "professional_removed": prof_removed,
            "target_keywords_added": kw_labeled,
            "target_keywords_removed": kw_removed,
        },
        "experience": exp_entries,
        "about": about,
        "gap_leak": gap_leak,
        "warnings": warnings,
    }


def default_out_path(adapted_path):
    slug = os.path.splitext(os.path.basename(adapted_path))[0]
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    return os.path.join("output", "diff", f"Diff{ts}_{slug}.json")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Diff-отчёт адаптации резюме «что было → что стало».")
    ap.add_argument("--base", required=True, help="Путь к базовому резюме (JSON).")
    ap.add_argument("--adapted", required=True, help="Путь к адаптированному резюме (JSON).")
    ap.add_argument("--plan", help="Путь к плану адаптации (JSON) для разметки covered/manual и ловли gap-утечки.")
    ap.add_argument("-o", "--output", help="Куда сохранить отчёт (по умолчанию output/diff/Diff...json).")
    args = ap.parse_args(argv)

    base = load_json(args.base)
    adapted = load_json(args.adapted)
    plan = load_json(args.plan) if args.plan else None

    report = build_report(base, adapted, plan, args.base, args.adapted, args.plan)

    out = args.output or default_out_path(args.adapted)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    s = report["summary"]
    print(f"Diff-отчёт адаптации сохранён: {out}")
    print(f"Навыки: +{s['professional_added']} / -{s['professional_removed']} (professional), "
          f"+{s['target_keywords_added']} / -{s['target_keywords_removed']} (target_keywords)")
    print(f"Стек проектов: +{s['technologies_added']} технологий")
    print(f"Формулировки: изменено достижений {s['achievements_changed']}, "
          f"блоков «о себе» {s['about_changed']}")
    if s["gap_leaks"]:
        print(f"ВНИМАНИЕ: gap-утечка в резюме — {s['gap_leaks']} ключ(ей)", file=sys.stderr)
    if s["warnings"]:
        print(f"Предупреждений: {s['warnings']}")
    # Код возврата: 0 — отчёт собран (в т.ч. с предупреждениями), ненулевой — только
    # ошибки чтения/JSON (load_json → sys.exit). gap-утечка не обрывает пайплайн:
    # это сигнал ревьюеру в теле отчёта, а не сбой инструмента.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

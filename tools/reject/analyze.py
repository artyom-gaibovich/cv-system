#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Движок разбора проблемной вакансии: реконструирует причину отказа из базового резюме,
требований вакансии (CSV-экспорт Prospector), текста отказа и — опционально — отчёта
валидации резюме (tools/review). Строит JSON-отчёт с ранжированными гипотезами.

Детерминированное ядро UC-003 (docs/use-cases/uc-003): реализует
  SS-001 — нормализация вакансии (переиспользует матчинг точечного режима),
  SS-002 — матчинг требований против опыта резюме → карта разрывов,
  SS-003 — классификация текста отказа (content/template/empty) + извлечение причины,
  SS-004 — посев и предварительное ранжирование гипотез причины.
Финальное ранжирование, формулировки и уточнения (RJ-004/009/011/014) — задача
навыка/LLM поверх этого посева: под них в каждой гипотезе оставлены поля llm_*.

Реализует детерминированную часть категории правил RJ (rules/categories/rj.json):
  RJ-002 (rejection_reason_extraction), RJ-003 (rejection_boilerplate),
  RJ-005 (coverage_gap), RJ-006 (experience_gap), RJ-007 (resume_depth_signal).

Чистый Python 3, без внешних зависимостей.

Пример:
    python3 tools/reject/analyze.py \
        --resume output/resumes/Version..._resume_slug.json \
        --vacancy-csv sources/prospector-artifacts/exports/20260905150413.csv \
        --rejection sources/rejections/ozon-golang.txt \
        --review output/review/Review..._slug.json
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
ADAPT_DIR = os.path.join(ROOT, "tools", "adapt")
sys.path.insert(0, ADAPT_DIR)

# Переиспользуем детерминированный матчинг точечного режима (резюме ↔ одна вакансия).
from plan_point import build_plan as build_point_plan  # noqa: E402
from plan import PROFILES  # noqa: E402

# RJ-003: маркеры вежливой отписки — сами по себе причины не несут.
BOILERPLATE_MARKERS = [
    "к сожалению", "спасибо за отклик", "благодарим за отклик", "благодарим за интерес",
    "не готовы предложить", "приняли решение", "большое количество откликов",
    "много откликов", "желаем успех", "желаем удачи", "рассмотрели ваш отклик",
    "рассмотрели ваше резюме", "не подошли", "вы нам не подходите",
]

# RJ-002: маркеры содержательной причины, зависящей от кандидата.
CONTENT_MARKERS = [
    "не хватает", "недостаточно опыта", "требуется опыт", "нужен опыт",
    "нет опыта", "мало опыта", "не соответствует требован", "не соответствуете требован",
    "отсутствует", "не указан", "ожидали", "ищем более опытн", "ищем кандидата с",
    "нужен уровень", "по стеку", "по технолог", "недостаточно навык", "слаб",
]

# RJ-008: маркеры внешней причины — правкой резюме не устраняются.
EXTERNAL_MARKERS = [
    "вакансия закрыта", "вакансия приостановлен", "остановили выбор на другом",
    "выбрали другого", "внутренн кандидат", "релокац", "переезд", "гео", "виза",
    "по зарплат", "уровень зарплат", "вилк", "не проходите по локац",
]

SENTENCE_SPLIT_RE = re.compile(r"[.!?\n]+")
YEARS_FROM_RE = re.compile(r"от\s+(\d+)", re.IGNORECASE)


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_rejection(args):
    """Текст отказа: из файла (--rejection) или строкой (--rejection-text). Может отсутствовать."""
    if args.rejection_text is not None:
        return args.rejection_text
    if args.rejection:
        if not os.path.exists(args.rejection):
            sys.exit(f"Ошибка: файл текста отказа не найден: {args.rejection}")
        with open(args.rejection, encoding="utf-8") as fh:
            return fh.read()
    return ""


def contains_any(text_low, needles):
    return [n for n in needles if n in text_low]


def classify_rejection(text):
    """RJ-002/RJ-003: класс отказа (content/template/empty) и извлечённая явная причина."""
    raw = (text or "").strip()
    low = raw.lower()
    if not raw:
        return {"class": "empty", "reason_sentences": [], "external_signals": [],
                "content_markers": [], "boilerplate_markers": []}

    content_hits = contains_any(low, CONTENT_MARKERS)
    boiler_hits = contains_any(low, BOILERPLATE_MARKERS)
    external_hits = contains_any(low, EXTERNAL_MARKERS)

    reason_sentences = []
    if content_hits or external_hits:
        for sent in SENTENCE_SPLIT_RE.split(raw):
            s = sent.strip()
            if not s:
                continue
            sl = s.lower()
            if any(m in sl for m in CONTENT_MARKERS) or any(m in sl for m in EXTERNAL_MARKERS):
                reason_sentences.append(s)

    if content_hits or external_hits:
        cls = "content"
    elif boiler_hits:
        cls = "template"
    else:
        # Короткий неопознанный текст — считаем отпиской; длинный — содержательным.
        cls = "template" if len(raw) < 160 else "content"

    return {"class": cls, "reason_sentences": reason_sentences,
            "external_signals": external_hits, "content_markers": content_hits,
            "boilerplate_markers": boiler_hits}


def experience_months(resume):
    """Совокупный стаж по опыту резюме в месяцах (duration_months или период start..end)."""
    total = 0
    now = datetime.now()
    for e in resume.get("experience") or []:
        period = e.get("period") or {}
        dm = period.get("duration_months")
        if isinstance(dm, int) and dm > 0:
            total += dm
            continue
        start = _parse_ym(period.get("start"))
        end_raw = period.get("end")
        end = now if (end_raw in (None, "", "present")) else _parse_ym(end_raw)
        if start and end:
            total += max(0, (end.year - start.year) * 12 + (end.month - start.month))
    return total


def _parse_ym(value):
    if not value:
        return None
    m = re.match(r"(\d{4})-(\d{1,2})", str(value))
    if not m:
        return None
    return datetime(int(m.group(1)), int(m.group(2)), 1)


# Коды опыта hh → минимально требуемые годы.
HH_EXPERIENCE_MIN = {
    "noexperience": 0, "between1and3": 1, "between3and6": 3, "morethan6": 6,
}


def required_min_years(experience_str):
    """Минимально требуемый вакансией опыт в годах: код hh (between3And6→3) или строка («От 3 лет»→3)."""
    if not experience_str:
        return None
    key = str(experience_str).strip().lower()
    if key in HH_EXPERIENCE_MIN:
        return HH_EXPERIENCE_MIN[key]
    m = YEARS_FROM_RE.search(experience_str)
    if m:
        return int(m.group(1))
    if "нет опыта" in key or "без опыта" in key:
        return 0
    return None


def confidence_of(score):
    if score >= 80:
        return "high"
    if score >= 50:
        return "medium"
    return "low"


def hypothesis(hid, source, cls, statement, signal, score, fix, terms=None):
    return {
        "id": hid,
        "source": source,          # rejection_text | coverage_gap | experience_gap | resume_depth | external
        "class": cls,              # candidate | external
        "statement": statement,
        "signal": signal,
        "terms": terms or [],
        "prelim_score": score,
        "confidence_prelim": confidence_of(score),
        "recommended_fix": fix,    # RJ-009: проверяемая правка-действие (посев)
        # Финализирует навык/LLM (RJ-004/014):
        "llm_confidence": None,
        "llm_rank": None,
        "llm_note": None,
    }


def seed_hypotheses(plan, rej, resume):
    """SS-004: посев гипотез из разрывов покрытия, сигнала отказа, грейда и глубины резюме."""
    out = []
    n = 0

    # RJ-002: подтверждённая текстом отказа причина — сильнейший сигнал.
    if rej["class"] == "content" and rej["reason_sentences"]:
        for sent in rej["reason_sentences"]:
            n += 1
            is_external = any(m in sent.lower() for m in EXTERNAL_MARKERS)
            out.append(hypothesis(
                f"H{n:02d}",
                "external" if is_external else "rejection_text",
                "external" if is_external else "candidate",
                "Причина названа в тексте отказа" + (" (внешняя)" if is_external else ""),
                sent,
                95 if is_external else 100,
                ("Внешняя причина — правкой резюме не устраняется; учесть при выборе вакансий (RJ-008)."
                 if is_external else "Устранить названную причину; сверить с картой разрывов ниже."),
            ))

    # RJ-005: разрыв покрытия ключевых требований — ведущий класс.
    gap = plan.get("gap") or []
    key_gap = [g["term"] for g in gap if g.get("channel") == 1]
    req_gap = [g["term"] for g in gap if g.get("channel") == 2 and g.get("field") == "requirements"]
    nth_gap = [g["term"] for g in gap if g.get("channel") == 2 and g.get("field") == "nice_to_have"]

    if key_gap:
        n += 1
        out.append(hypothesis(
            f"H{n:02d}", "coverage_gap", "candidate",
            "Не покрыты ключевые навыки вакансии (key_skills)",
            f"gap key_skills: {', '.join(key_gap)}",
            min(95, 70 + 3 * len(key_gap)),
            "Отразить в опыте подтверждённые проекты с этими навыками; при реальном опыте — вынести в навыки и текст (канал 2).",
            terms=key_gap,
        ))
    if req_gap:
        n += 1
        out.append(hypothesis(
            f"H{n:02d}", "coverage_gap", "candidate",
            "Не покрыты обязательные требования вакансии (requirements)",
            f"gap requirements: {', '.join(req_gap)}",
            min(90, 55 + 2 * len(req_gap)),
            "Показать в достижениях закрытие этих требований механизмом и результатом.",
            terms=req_gap,
        ))
    if nth_gap:
        n += 1
        out.append(hypothesis(
            f"H{n:02d}", "coverage_gap", "candidate",
            "Не покрыты желательные требования (nice-to-have)",
            f"gap nice_to_have: {', '.join(nth_gap)}",
            min(60, 30 + len(nth_gap)),
            "Добрать при наличии реального опыта; низкий приоритет относительно обязательных.",
            terms=nth_gap,
        ))

    # RJ-006: несоответствие грейда/опыта — отдельная гипотеза.
    exp_str = (plan.get("meta") or {}).get("vacancy", {}).get("experience")
    req_years = required_min_years(exp_str)
    have_years = round(experience_months(resume) / 12.0, 1)
    if req_years is not None:
        clear_mismatch = have_years + 0.5 < req_years
        if clear_mismatch or req_years >= 3:
            n += 1
            score = 65 if clear_mismatch else 40
            out.append(hypothesis(
                f"H{n:02d}", "experience_gap", "candidate",
                "Возможное несоответствие требуемому опыту/грейду",
                f"вакансия: {exp_str} (мин ~{req_years} г.); в резюме ~{have_years} г.",
                score,
                "Показать релевантный стаж явно (годы, грейд-маркеры) либо таргетировать вакансии под текущий грейд.",
            ))

    # RJ-007: правдоподобие/глубина резюме как причина (по отчёту валидации).
    review = plan.get("_review")
    if review:
        summary = review.get("summary") or {}
        gate = review.get("gate") or {}
        overall = summary.get("overall_prelim")
        if overall in ("fail", "weak"):
            n += 1
            score = 55 if overall == "fail" else 40
            out.append(hypothesis(
                f"H{n:02d}", "resume_depth", "candidate",
                "Слабая доказательная глубина резюме (правдоподобие)",
                f"валидация: вердикт {overall}, полых {summary.get('hollow_achievements')}/{summary.get('achievements_total')}; {gate.get('reason','')}",
                score,
                "Прогнать resume-review и переписать полые/клишированные пункты с механизмом и результатом (FX).",
            ))

    # RJ-004: предварительное ранжирование по силе сигнала.
    out.sort(key=lambda h: h["prelim_score"], reverse=True)
    for i, h in enumerate(out, 1):
        h["prelim_rank"] = i
    return out


def build_report(args):
    resume = load_json(args.resume)

    # Матчинг резюме ↔ вакансия (детерминированное ядро точечного режима).
    point_args = argparse.Namespace(
        resume=args.resume, vacancy_csv=args.vacancy_csv,
        profile=args.profile, fidelity="honest", cap=args.cap, target_role=None,
    )
    plan = build_point_plan(point_args)

    if args.review:
        plan["_review"] = load_json(args.review)

    rej = classify_rejection(read_rejection(args))
    hyps = seed_hypotheses(plan, rej, resume)

    m = plan["meta"]
    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "rejection",
            "resume": os.path.abspath(args.resume),
            "vacancy_csv": os.path.abspath(args.vacancy_csv),
            "rejection_source": (os.path.abspath(args.rejection) if args.rejection else "inline/none"),
            "review": (os.path.abspath(args.review) if args.review else None),
            "target_role": m.get("target_role"),
            "vacancy": m.get("vacancy"),
            "rules": "rules/categories/rj.json (+ FX/CR через review)",
        },
        "rejection": {
            "class": rej["class"],
            "reason_sentences": rej["reason_sentences"],
            "external_signals": rej["external_signals"],
            "content_markers": rej["content_markers"],
            "boilerplate_markers": rej["boilerplate_markers"],
            "carries_cause": rej["class"] == "content",
        },
        "coverage": plan["coverage"],
        "vacancy_demand": plan["vacancy_demand"],
        "gap": plan["gap"],
        "hypotheses": hyps,
        "gate": {
            "reconstructed": rej["class"] != "content",
            "note": ("Причина реконструирована по разрывам и правилам — текст отказа "
                     "не несёт причины (RJ-003); уверенность гипотез снижена (RJ-002/014)."
                     if rej["class"] != "content"
                     else "В тексте отказа есть явная причина — она ведущая; матчинг уточняет и детализирует (RJ-002)."),
        },
    }


def default_out_path(resume_path):
    slug = os.path.splitext(os.path.basename(resume_path))[0]
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    return os.path.join("output", "reject", f"Reject{ts}_{slug}.json")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Разбор проблемной вакансии: JSON-отчёт с гипотезами причины отказа (RJ, UC-003).")
    ap.add_argument("--resume", required=True, help="Путь к базовому резюме (каноническая JSON-структура).")
    ap.add_argument("--vacancy-csv", dest="vacancy_csv", required=True,
                    help="CSV-экспорт Prospector ровно с одной вакансией.")
    ap.add_argument("--rejection", help="Путь к файлу с текстом отказа (опционально).")
    ap.add_argument("--rejection-text", dest="rejection_text",
                    help="Текст отказа строкой (опционально, приоритетнее --rejection).")
    ap.add_argument("--review", help="Отчёт валидации резюме tools/review (опционально) — сигнал глубины для RJ-007.")
    ap.add_argument("--profile", choices=sorted(PROFILES), default="balance",
                    help="Профиль плотности матчинга: monster | techie | balance (по умолчанию balance).")
    ap.add_argument("--cap", type=int, default=30, help="Кэп списка навыков в матчинге (по умолчанию 30).")
    ap.add_argument("-o", "--output", help="Куда сохранить отчёт (по умолчанию output/reject/Reject...json).")
    args = ap.parse_args(argv)

    report = build_report(args)
    out = args.output or default_out_path(args.resume)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    r = report["rejection"]
    v = report["meta"]["vacancy"] or {}
    print(f"Отчёт разбора отказа сохранён: {out}")
    print(f"Вакансия: {v.get('title')} (id {v.get('vacancy_id')}) — {v.get('employer')}")
    print(f"Класс отказа: {r['class']} | несёт причину: {'да' if r['carries_cause'] else 'нет (реконструкция)'}")
    print(f"Покрытие требований: навыки {report['coverage'].get('skills_pct')}% | общее {report['coverage'].get('overall_pct')}%")
    print(f"Гипотез причины: {len(report['hypotheses'])}")
    for h in report["hypotheses"][:5]:
        print(f"  {h['prelim_rank']}. [{h['confidence_prelim']}] {h['statement']} — {h['signal']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

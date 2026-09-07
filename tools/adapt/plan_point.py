#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Движок точечного режима адаптации резюме: строит план адаптации из CSV-экспорта
одной конкретной вакансии (Prospector) и базового резюме.

Детерминированное ядро UC-002 (docs/use-cases/uc-002): реализует
  SS-001 — валидация входов (резюме каноническое, CSV ровно с одной вакансией),
  SS-003 — приоритизированный словарь требований вакансии по полям CSV,
  SS-004 — разделение covered/gap по evidence из базового резюме,
  SS-005 — список навыков из covered key_skills под кэп.
Судьба неподтверждённого (gap) задаётся политикой достоверности (--fidelity):
  honest    — только показ (в резюме не инжектится),
  augment   — кандидаты на ручное включение после интейка,
  overreach — инжект неподтверждённого в резюме (приукрашивание сверх опыта, SD-BR-006).
Формулировки (SS-006) — задача навыка/LLM поверх этого плана; здесь только отбор.

Отличие от нишевого plan.py: сигнал приоритета — поле вакансии
(key_skills/requirements/nice_to_have — обязательные, responsibilities — значимый),
а не df_pct по пулу вакансий. Синонимы, стоп-слова и доменный словарь переиспользуются
из lexicon.json.

Чистый Python 3, без внешних зависимостей.

Пример:
    python3 tools/adapt/plan_point.py \
        --resume output/resumes/Version..._resume_slug.json \
        --vacancy-csv sources/prospector-artifacts/exports/20260905150413.csv \
        --profile balance --fidelity honest --cap 30
"""

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Переиспользуем детерминированное ядро нишевого движка.
from plan import (  # noqa: E402
    load_lexicon,
    canonicalize,
    tokenize,
    normalize,
    resume_evidence,
    is_covered,
    cap_for_profile,
    LANG_RE,
    PROFILES,
)

FIDELITIES = {"honest", "augment", "overreach"}

# Приоритет поля вакансии определяет порядок отбора под кэп и ранжирование канала 2.
# key_skills/requirements/nice_to_have — обязательные; responsibilities — значимый.
FIELD_PRIORITY = {
    "key_skills": 4,
    "requirements": 3,
    "nice_to_have": 2,
    "responsibilities": 1,
}


def read_single_vacancy(path):
    """Читает CSV-экспорт Prospector; требует ровно одну строку-вакансию (SS-001, A1/A2)."""
    if not os.path.exists(path):
        sys.exit(f"Ошибка (A1): CSV вакансии не найден: {path}")
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        sys.exit(f"Ошибка (A1): в CSV нет ни одной вакансии: {path}")
    if len(rows) > 1:
        sys.exit(
            f"Ошибка (A2): точечный режим требует ровно одну вакансию, а в CSV их {len(rows)}. "
            "Сузьте CSV до одной строки или укажите целевой vacancy_id."
        )
    return rows[0]


def split_list_field(value):
    """key_skills — список через запятую."""
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def split_lines_field(value):
    """requirements/responsibilities/nice_to_have — построчные формулировки."""
    return [ln.strip() for ln in (value or "").splitlines() if ln.strip()]


def collect_key_skills(raw_skills, synonyms, stopwords):
    """Канал 1: явные хард-скиллы вакансии. Канонизация + дедуп, отсев стоп-слов и языков."""
    best = {}
    for name in raw_skills:
        n = normalize(name)
        if not n or n in stopwords or LANG_RE.search(n):
            continue
        toks = tokenize(n)
        if toks and all(t in stopwords for t in toks):
            continue
        canon = canonicalize(n, synonyms)
        best.setdefault(canon, {"term": canon, "field": "key_skills", "raw": n})
    return list(best.values())


def collect_field_terms(phrases, field, synonyms, stopwords, whitelist):
    """Канал 2: из построчных формулировок вынимаем whitelisted-токены как термины требований."""
    out = []
    seen = set()
    for phrase in phrases:
        for tok in tokenize(phrase):
            if tok in stopwords or LANG_RE.search(tok):
                continue
            canon = canonicalize(tok, synonyms)
            if canon in stopwords:
                continue
            if canon not in whitelist and tok not in whitelist:
                continue
            if canon in seen:
                continue
            seen.add(canon)
            out.append({"term": canon, "field": field, "raw": tok})
    return out


def build_whitelist(key_skills, whitelist_extra):
    """Whitelist токенов канала 2 = токены имён key_skills ∪ доменный словарь."""
    tokens = set(whitelist_extra)
    for s in key_skills:
        tokens.update(tokenize(s["term"]))
        tokens.update(tokenize(s["raw"]))
    return tokens


def mark_covered(items, evidence_text, evidence_tokens):
    for it in items:
        it["covered"] = is_covered(it["term"], evidence_text, evidence_tokens)
    return items


def coverage_pct(covered_count, gap_count):
    total = covered_count + gap_count
    return round(100.0 * covered_count / total, 1) if total else 0.0


def build_plan(args):
    stopwords, synonyms, whitelist_extra = load_lexicon()

    with open(args.resume, encoding="utf-8") as fh:
        resume = json.load(fh)

    vac = read_single_vacancy(args.vacancy_csv)

    key_skills = collect_key_skills(split_list_field(vac.get("key_skills")), synonyms, stopwords)
    whitelist = build_whitelist(key_skills, whitelist_extra)

    req_phrases = split_lines_field(vac.get("requirements"))
    resp_phrases = split_lines_field(vac.get("responsibilities"))
    nth_phrases = split_lines_field(vac.get("nice_to_have"))

    req_terms = collect_field_terms(req_phrases, "requirements", synonyms, stopwords, whitelist)
    resp_terms = collect_field_terms(resp_phrases, "responsibilities", synonyms, stopwords, whitelist)
    nth_terms = collect_field_terms(nth_phrases, "nice_to_have", synonyms, stopwords, whitelist)

    # A4: вакансия бедна — нет ни навыков, ни распознанных требований.
    if not key_skills and not (req_terms or resp_terms or nth_terms):
        sys.exit(
            "Ошибка (A4): в вакансии не распознано ни одного навыка/требования. "
            "Проверьте поля key_skills/requirements/responsibilities/nice_to_have или выберите другую вакансию."
        )

    evidence_text, evidence_tokens = resume_evidence(resume)

    mark_covered(key_skills, evidence_text, evidence_tokens)

    # Канал 2: объединяем требования/обязанности/«будет плюсом», дедуп по канону,
    # исключая то, что уже в key_skills; приоритет — по полю вакансии.
    ch1_terms = {s["term"] for s in key_skills}
    channel2_all, seen = [], set(ch1_terms)
    for bucket in (req_terms, nth_terms, resp_terms):
        for it in bucket:
            if it["term"] in seen:
                continue
            seen.add(it["term"])
            channel2_all.append(it)
    mark_covered(channel2_all, evidence_text, evidence_tokens)

    def field_rank(it):
        return (FIELD_PRIORITY.get(it["field"], 0), it["term"])

    # Канал 1: covered key_skills под кэп (порядок вакансии сохраняется).
    cap = cap_for_profile(args.profile, args.cap)
    skills_cov = [s for s in key_skills if s["covered"]]
    skills_gap = [s for s in key_skills if not s["covered"]]
    channel1 = [
        {"term": s["term"], "field": s["field"], "covered": True} for s in skills_cov
    ][:cap]

    # Канал 2: covered-термины по приоритету поля.
    ch2_cov = sorted([it for it in channel2_all if it["covered"]], key=field_rank, reverse=True)
    ch2_gap = [it for it in channel2_all if not it["covered"]]
    channel2 = [{"term": it["term"], "field": it["field"], "covered": True} for it in ch2_cov]

    # gap по всем каналам (показывается во всех режимах).
    gap = [{"term": s["term"], "field": s["field"], "channel": 1} for s in skills_gap]
    gap += sorted(
        [{"term": it["term"], "field": it["field"], "channel": 2} for it in ch2_gap],
        key=lambda r: FIELD_PRIORITY.get(r["field"], 0),
        reverse=True,
    )

    # Политика достоверности: судьба неподтверждённого.
    candidates, inject = [], []
    if args.fidelity == "augment":
        candidates = list(gap)          # кандидаты на ручное включение после интейка
    elif args.fidelity == "overreach":
        inject = list(gap)              # система инжектит неподтверждённое (SD-BR-006)

    covered_total = len(skills_cov) + len(ch2_cov)
    gap_total = len(skills_gap) + len(ch2_gap)

    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "point",
            "profile": args.profile,
            "fidelity": args.fidelity,
            "cap": cap,
            "resume": os.path.abspath(args.resume),
            "vacancy_csv": os.path.abspath(args.vacancy_csv),
            "target_role": args.target_role
            or vac.get("title")
            or (resume.get("meta") or {}).get("target_role"),
            "vacancy": {
                "vacancy_id": vac.get("vacancy_id"),
                "title": vac.get("title"),
                "employer": vac.get("employer"),
                "experience": vac.get("experience"),
                "url": vac.get("url"),
            },
        },
        "coverage": {
            "skills_pct": coverage_pct(len(skills_cov), len(skills_gap)),
            "overall_pct": coverage_pct(covered_total, gap_total),
            "skills_covered": len(skills_cov),
            "skills_gap": len(skills_gap),
            "channel2_covered": len(ch2_cov),
            "gap_total": gap_total,
        },
        # Сырые формулировки вакансии — для прицельной переформулировки навыком (SS-006).
        "vacancy_demand": {
            "requirements_phrases": req_phrases,
            "responsibilities_phrases": resp_phrases,
            "nice_to_have_phrases": nth_phrases,
        },
        "channel1_skills": channel1,
        "channel2_terms": channel2,
        "gap": gap,
        "candidates": candidates,
        "inject": inject,
    }


def default_out_path(resume_path):
    slug = os.path.splitext(os.path.basename(resume_path))[0]
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    return os.path.join("output", "adapt", f"PlanPoint{ts}_{slug}.json")


def main(argv=None):
    ap = argparse.ArgumentParser(description="План точечной адаптации резюме под одну вакансию (UC-002).")
    ap.add_argument("--resume", required=True, help="Путь к базовому резюме (каноническая JSON-структура).")
    ap.add_argument("--vacancy-csv", dest="vacancy_csv", required=True,
                    help="CSV-экспорт Prospector ровно с одной вакансией.")
    ap.add_argument("--profile", choices=sorted(PROFILES), default="balance",
                    help="Профиль плотности: monster | techie | balance (по умолчанию balance).")
    ap.add_argument("--fidelity", choices=sorted(FIDELITIES), default="honest",
                    help="Политика достоверности: honest | augment | overreach (по умолчанию honest).")
    ap.add_argument("--cap", type=int, default=30, help="Кэп списка навыков (по умолчанию 30).")
    ap.add_argument("--target-role", help="Целевая роль (иначе title вакансии или meta.target_role резюме).")
    ap.add_argument("-o", "--output", help="Куда сохранить план (по умолчанию output/adapt/PlanPoint...json).")
    args = ap.parse_args(argv)

    plan = build_plan(args)

    out = args.output or default_out_path(args.resume)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=2)

    cov = plan["coverage"]
    m = plan["meta"]
    print(f"План точечной адаптации сохранён: {out}")
    print(f"Вакансия: {m['vacancy']['title']} (id {m['vacancy']['vacancy_id']}) — {m['vacancy']['employer']}")
    print(f"Профиль: {m['profile']}, политика достоверности: {m['fidelity']}, кэп навыков: {m['cap']}")
    print(f"Покрытие навыков вакансии: {cov['skills_pct']}% | общее: {cov['overall_pct']}%")
    print(f"Навыков covered: {cov['skills_covered']} | в списке (канал 1): {len(plan['channel1_skills'])}")
    print(f"Терминов канала 2 (covered): {cov['channel2_covered']}")
    print(f"gap-ключей: {cov['gap_total']} | кандидатов на добор: {len(plan['candidates'])} | к инжекту: {len(plan['inject'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

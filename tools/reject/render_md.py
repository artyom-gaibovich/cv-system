#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Компилятор отчёта разбора отказа: JSON-отчёт (tools/reject/analyze.py) → Markdown
для просмотра глазами. JSON — источник истины, Markdown — представление.

Пример:
    python3 tools/reject/render_md.py output/reject/Reject..._slug.json -o out.md
"""

import argparse
import json
import os

CLASS_LABEL = {
    "content": "содержательный (есть причина)",
    "template": "шаблонный (отписка)",
    "empty": "пустой / отсутствует",
}
CONF_LABEL = {"high": "высокая", "medium": "средняя", "low": "низкая"}
SOURCE_LABEL = {
    "rejection_text": "текст отказа",
    "coverage_gap": "разрыв покрытия",
    "experience_gap": "грейд/опыт",
    "resume_depth": "глубина резюме",
    "external": "внешняя причина",
}


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def render(report):
    m = report["meta"]
    v = m.get("vacancy") or {}
    rej = report["rejection"]
    cov = report["coverage"]
    L = []
    L.append(f"# Разбор отказа — {v.get('employer') or '—'}, {v.get('title') or '—'}")
    L.append("")
    L.append(f"Реконструкция причины отказа по резюме `{m.get('resume')}` и вакансии id {v.get('vacancy_id') or '—'}.")
    L.append("")
    L.append("---")
    L.append("")

    # Метаданные
    L.append("## Метаданные")
    L.append("")
    L.append("| Поле | Значение |")
    L.append("|------|----------|")
    L.append(f"| Вакансия | {v.get('title') or '—'} |")
    L.append(f"| Работодатель | {v.get('employer') or '—'} |")
    L.append(f"| id вакансии | {v.get('vacancy_id') or '—'} |")
    L.append(f"| Требуемый опыт | {v.get('experience') or '—'} |")
    L.append(f"| Целевая роль | {m.get('target_role') or '—'} |")
    L.append(f"| Сформировано | {m.get('generated_at')} |")
    L.append(f"| Правила | {m.get('rules')} |")
    L.append("")

    # Классификация отказа
    L.append("## Классификация отказа")
    L.append("")
    L.append(f"- Класс: **{CLASS_LABEL.get(rej['class'], rej['class'])}**")
    L.append(f"- Несёт причину: **{'да' if rej['carries_cause'] else 'нет — причина реконструирована'}**")
    if rej.get("reason_sentences"):
        L.append("- Извлечённые формулировки причины:")
        for s in rej["reason_sentences"]:
            L.append(f"  - {s}")
    if rej.get("external_signals"):
        L.append(f"- Сигналы внешней причины: {', '.join(rej['external_signals'])}")
    L.append("")
    L.append(f"> **Примечание:** {report['gate']['note']}")
    L.append("")

    # Покрытие требований
    L.append("## Покрытие требований")
    L.append("")
    L.append("| Метрика | Значение |")
    L.append("|---------|----------|")
    L.append(f"| Покрытие навыков (key_skills) | {cov.get('skills_pct')}% |")
    L.append(f"| Покрытие общее | {cov.get('overall_pct')}% |")
    L.append(f"| Навыков покрыто / gap | {cov.get('skills_covered')} / {cov.get('skills_gap')} |")
    L.append(f"| Требований (канал 2) покрыто | {cov.get('channel2_covered')} |")
    L.append(f"| gap всего | {cov.get('gap_total')} |")
    L.append("")

    # Ранжированные гипотезы
    L.append("## Ранжированные гипотезы причины")
    L.append("")
    L.append("| # | Уверенность | Источник | Гипотеза | Сигнал |")
    L.append("|---|-------------|----------|----------|--------|")
    for h in report["hypotheses"]:
        conf = CONF_LABEL.get(h["confidence_prelim"], h["confidence_prelim"])
        src = SOURCE_LABEL.get(h["source"], h["source"])
        L.append(f"| {h['prelim_rank']} | {conf} | {src} | {h['statement']} | {h['signal']} |")
    if not report["hypotheses"]:
        L.append("| — | — | — | Гипотез не выделено: требования покрыты, отказ без причины | — |")
    L.append("")

    # Правки под гипотезы
    L.append("## Правки под гипотезы")
    L.append("")
    for h in report["hypotheses"]:
        L.append(f"- **{h['prelim_rank']}. {h['statement']}** ({SOURCE_LABEL.get(h['source'], h['source'])}): {h['recommended_fix']}")
    if not report["hypotheses"]:
        L.append("- Нет: требования покрыты опытом, дефектов не выявлено.")
    L.append("")

    # Разрывы покрытия (детально)
    gap = report.get("gap") or []
    L.append("## Разрывы покрытия (детально)")
    L.append("")
    if gap:
        L.append("| Термин | Поле | Канал |")
        L.append("|--------|------|-------|")
        for g in gap:
            L.append(f"| {g.get('term')} | {g.get('field')} | {g.get('channel')} |")
    else:
        L.append("Разрывов покрытия не выявлено.")
    L.append("")

    L.append("---")
    L.append("")
    L.append("> **Важно:** причина отказа реконструирована, а не сообщена нанимателем (RJ-013). "
             "Гипотезы — рекомендация под ревью соискателя; правки применяются по его решению.")
    L.append("")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Компиляция отчёта разбора отказа в Markdown (RJ).")
    ap.add_argument("report", help="JSON-отчёт tools/reject/analyze.py.")
    ap.add_argument("-o", "--output", help="Куда сохранить Markdown (по умолчанию рядом с JSON).")
    args = ap.parse_args(argv)

    report = load(args.report)
    md = render(report)
    out = args.output or os.path.splitext(args.report)[0] + ".md"
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(md)
    print(f"Markdown отчёта разбора отказа сохранён: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

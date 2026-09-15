#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Компилятор отчёта валидации резюме: JSON-отчёт (tools/review/report.py) → Markdown
для просмотра глазами. JSON — источник истины, Markdown — представление.

Пример:
    python3 tools/review/render_md.py output/review/Review..._slug.json -o out.md
"""

import argparse
import json
import os

VERDICT_LABEL = {
    "specific": "конкретный",
    "thin": "тонкий",
    "low_depth": "полый",
    "pass": "PASS",
    "weak": "WEAK",
    "fail": "FAIL",
}


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def fx_questions():
    fx_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                           "rules", "categories", "fx.json")
    try:
        fx = load(os.path.abspath(fx_path))
        return fx.get("elicitation", {}).get("questions", [])
    except OSError:
        return []


def render(report):
    s = report["summary"]
    g = report["gate"]
    lines = []
    lines.append("# Отчёт валидации резюме")
    lines.append("")
    lines.append(f"Резюме: `{report['meta'].get('resume')}`")
    lines.append(f"Правила: {report['meta'].get('rules')}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## Итог")
    lines.append("")
    lines.append("| Показатель | Значение |")
    lines.append("|------------|----------|")
    lines.append(f"| Предварительный вердикт | **{VERDICT_LABEL.get(s['overall_prelim'], s['overall_prelim'])}** |")
    lines.append(f"| Достижений всего | {s['achievements_total']} |")
    lines.append(f"| Полых / тонких | {s['hollow_achievements']} / {s.get('thin_achievements', 0)} |")
    lines.append(f"| Доля низкой глубины | {int(s.get('low_depth_ratio', 0)*100)}% |")
    lines.append(f"| Схожесть стека между работами | {s['cross_job_similarity_avg']} |")
    lines.append(f"| Гейт адаптации | {'ПРОЙДЕН' if g['proceed_to_adapt'] else '**НЕ ПРОЙДЕН**'} |")
    lines.append("")
    lines.append(f"> **Гейт:** {g['reason']}")
    lines.append("")

    dup = s.get("duplicate_skill_groups") or []
    stack_findings = report["sections"].get("skills_and_stack_findings") or []
    if stack_findings:
        lines.append("## Навыки и стек")
        lines.append("")
        for f in stack_findings:
            lines.append(f"- **{f['rule']}** ({f['severity']}): {f['note']}")
        lines.append("")

    lines.append("## Опыт по пунктам")
    lines.append("")
    for e in report["sections"]["experience"]:
        lines.append(f"### {e.get('company')} — {e.get('position') or ''}".rstrip(" —"))
        lines.append("")
        for proj in e.get("projects") or []:
            if proj.get("name"):
                lines.append(f"#### Проект: {proj['name']}")
                lines.append("")
            for a in proj.get("achievements") or []:
                v = a.get("llm_verdict") or a["verdict_prelim"]
                lines.append(f"- [{VERDICT_LABEL.get(v, v)}] {a['quote']}")
                for f in a.get("findings", []):
                    lines.append(f"    - {f['rule']} ({f['severity']}): {f['note']}")
            lines.append("")

    if not g["proceed_to_adapt"]:
        qs = fx_questions()
        if qs:
            lines.append("## Вопросы кандидату (добор глубины)")
            lines.append("")
            lines.append("> Резюме не прошло гейт: глубину нельзя дописать за кандидата. Эти вопросы вытягивают проверяемые детали.")
            lines.append("")
            for q in qs:
                lines.append(f"- {q}")
            lines.append("")

    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Отчёт валидации JSON → Markdown.")
    ap.add_argument("report", help="Путь к JSON-отчёту валидации.")
    ap.add_argument("-o", "--output", help="Куда сохранить Markdown.")
    args = ap.parse_args(argv)

    report = load(args.report)
    md = render(report)

    if args.output:
        os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(md)
        print(f"Markdown сохранён: {args.output}")
    else:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

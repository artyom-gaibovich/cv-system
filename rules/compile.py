#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Компилятор реестра правил: JSON категорий и ролей → Markdown в docs/rules/.

JSON — источник истины, Markdown — производное представление. Сгенерированные файлы
править нельзя: правится JSON, затем `make rules-md`.

Пример:
    python3 rules/compile.py
"""

import glob
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
CATEGORIES_DIR = os.path.join(HERE, "categories")
ROLES_DIR = os.path.join(HERE, "roles")
OUT_DIR = os.path.join(ROOT, "docs", "rules")

GEN_NOTE = "> **Сгенерировано** из JSON-реестра `rules/` компилятором `rules/compile.py`. Не редактировать вручную — правьте JSON и запускайте `make rules-md`."


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def version_table(version):
    lines = ["## Версионирование", "",
             "| Версия | Дата | Задача | Агент | Модель | Описание изменений |",
             "|--------|------|--------|-------|--------|--------------------|"]
    for v in version or []:
        lines.append(f"| {v.get('version')} | {v.get('date')} | {v.get('task')} | "
                     f"{v.get('agent')} | {v.get('model')} | {v.get('changes')} |")
    return lines


def render_category(data):
    c = data["category"]
    L = [f"# Категория правил {c['id']}: {c['name']}", "", GEN_NOTE, "",
         c.get("purpose", ""), "",
         f"- Тип: {c.get('kind')}", f"- Ролеагностичность: {c.get('role_agnostic')}",
         f"- Шкала важности: {', '.join(c.get('severity_scale', []))}", ""]
    if c.get("provenance"):
        L += [f"> Источник: {c['provenance']}", ""]
    L += ["---", "", "## Правила", "",
          "| ID | Важность | Проверка | Правило |", "|----|----------|----------|---------|"]
    for r in data.get("rules", []):
        L.append(f"| {r['id']} | {r.get('severity','')} | {r.get('check','')} | {r.get('statement','')} |")
    L.append("")
    for r in data.get("rules", []):
        L += [f"### {r['id']}", "", f"**{r.get('statement','')}**", ""]
        if r.get("rationale"):
            L += [f"Обоснование: {r['rationale']}", ""]
        if r.get("detector"):
            L += [f"Детектор: `{r['detector']}`", ""]
        ex = r.get("example")
        if ex:
            L += ["```text", f"❌ {ex.get('bad','')}", f"✅ {ex.get('good','')}", "```", ""]
    L += ["---", ""] + version_table(data.get("version"))
    return "\n".join(L) + "\n"


def render_role(data):
    r = data["role"]
    title = f"{r['name']}"
    if r.get("seniority") and r["seniority"] != "*":
        title += f" — {r['seniority']}"
    L = [f"# Пак роли: {title}", "", GEN_NOTE, "", r.get("description", ""), ""]
    if data.get("positioning"):
        L += ["## Позиционирование", "", data["positioning"], ""]
    stack = data.get("plausible_stack") or {}
    if stack:
        L += ["## Правдоподобный стек", ""]
        for group, items in stack.items():
            L.append(f"- **{group}:** {', '.join(items)}")
        L.append("")
    for header, key in (("Архетипы достижений", "achievement_archetypes"),
                        ("Специфика роли", "role_specifics"),
                        ("Красные флаги", "red_flags")):
        vals = data.get(key) or []
        if vals:
            L += [f"## {header}", ""] + [f"- {v}" for v in vals] + [""]
    for ex in data.get("about_examples") or []:
        L += ["## Блок «О себе»", "", "```text", f"❌ {ex.get('bad','')}", f"✅ {ex.get('good','')}", "```", ""]
    L += ["---", ""] + version_table(data.get("version"))
    return "\n".join(L) + "\n"


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return os.path.relpath(path, ROOT)


def main():
    written = []
    for jf in sorted(glob.glob(os.path.join(CATEGORIES_DIR, "*.json"))):
        data = load(jf)
        name = os.path.splitext(os.path.basename(jf))[0]
        written.append(write(os.path.join(OUT_DIR, "categories", f"{name}.md"), render_category(data)))
    for jf in sorted(glob.glob(os.path.join(ROLES_DIR, "*", "*.json"))):
        data = load(jf)
        role = os.path.basename(os.path.dirname(jf))
        name = os.path.splitext(os.path.basename(jf))[0]
        written.append(write(os.path.join(OUT_DIR, "roles", role, f"{name}.md"), render_role(data)))

    index = ["# Правила резюме (сгенерировано)", "", GEN_NOTE, "",
             "Источник истины — JSON в `rules/`. Ниже — скомпилированные представления.", "",
             "## Категории", ""]
    for jf in sorted(glob.glob(os.path.join(CATEGORIES_DIR, "*.json"))):
        name = os.path.splitext(os.path.basename(jf))[0]
        c = load(jf)["category"]
        index.append(f"- [{c['id']} — {c['name']}](./categories/{name}.md)")
    index += ["", "## Роли", ""]
    for jf in sorted(glob.glob(os.path.join(ROLES_DIR, "*", "*.json"))):
        role = os.path.basename(os.path.dirname(jf))
        name = os.path.splitext(os.path.basename(jf))[0]
        index.append(f"- [{role}/{name}](./roles/{role}/{name}.md)")
    written.append(write(os.path.join(OUT_DIR, "README.md"), "\n".join(index) + "\n"))

    print(f"Скомпилировано файлов: {len(written)}")
    for w in written:
        print(f"  {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

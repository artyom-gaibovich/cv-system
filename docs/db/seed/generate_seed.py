#!/usr/bin/env python3
"""Генератор сид-данных для реляционной модели cv-system.

Читает источники истины (rules/**/*.json и одно каноническое резюме) и
генерирует SQL-сид:
  * docs/db/seed/rules_seed.sql  — категории, правила, паки ролей, история версий;
  * docs/db/seed/resume_seed.sql — кандидат и одна версия резюме со всем деревом.

БД не создаётся и не трогается — на выходе только .sql-файлы. Повторный запуск
воспроизводит сид из актуального JSON (JSON остаётся источником истины).

Запуск:
    python3 docs/db/seed/generate_seed.py
"""

import glob
import json
import os

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
RULES_CATS = os.path.join(REPO, "rules", "categories")
RULES_ROLES = os.path.join(REPO, "rules", "roles")
RESUME_FILE = os.path.join(
    REPO, "output", "resumes",
    "Version20260912121500_resume_gaibovich-artem-alekseevich_base.json",
)
OUT_DIR = os.path.join(REPO, "docs", "db", "seed")

HEADER = (
    "-- СГЕНЕРИРОВАНО docs/db/seed/generate_seed.py — не править вручную.\n"
    "-- Источник истины: {src}\n"
    "-- Выполнять после docs/db/schema.sql. БД здесь не создаётся.\n\n"
)


def q(value):
    """Строковый литерал SQL с экранированием кавычек; None → NULL."""
    if value is None:
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def num(value):
    return "NULL" if value is None else str(value)


def date_lit(value):
    return "NULL" if value is None else "DATE " + q(value)


def ts_lit(value):
    return "NULL" if value is None else "TIMESTAMPTZ " + q(value)


# =============================================================================
# Домен rules
# =============================================================================

def gen_rules():
    lines = [HEADER.format(src="rules/categories/*.json, rules/roles/*/*.json")]

    # --- категории и правила ---
    for path in sorted(glob.glob(os.path.join(RULES_CATS, "*.json"))):
        data = json.load(open(path, encoding="utf-8"))
        cat = data["category"]
        lines.append(f"-- category {cat['id']} ({os.path.basename(path)})")
        lines.append(
            "INSERT INTO rules.category (id, name, purpose, kind, role_agnostic, provenance) VALUES ("
            f"{q(cat['id'])}, {q(cat['name'])}, {q(cat['purpose'])}, {q(cat['kind'])}, "
            f"{str(cat.get('role_agnostic', True)).upper()}, {q(cat.get('provenance'))});"
        )
        for pos, level in enumerate(cat.get("severity_scale", [])):
            lines.append(
                "INSERT INTO rules.category_severity (category_id, level, position) VALUES ("
                f"{q(cat['id'])}, {q(level)}, {pos});"
            )

        for ord_, rule in enumerate(data["rules"]):
            ex = rule.get("example") or {}
            lines.append(
                "INSERT INTO rules.rule (id, category_id, severity, check_method, statement, "
                "rationale, detector, example_bad, example_good, ord) VALUES ("
                f"{q(rule['id'])}, {q(cat['id'])}, {q(rule['severity'])}, {q(rule['check'])}, "
                f"{q(rule['statement'])}, {q(rule.get('rationale'))}, {q(rule.get('detector'))}, "
                f"{q(ex.get('bad'))}, {q(ex.get('good'))}, {ord_});"
            )
            applies = rule.get("applies_to") or {}
            for field, table, col in (
                ("roles", "rule_applies_role", "role"),
                ("seniority", "rule_applies_seniority", "seniority"),
                ("sections", "rule_applies_section", "section"),
                ("platforms", "rule_applies_platform", "platform"),
            ):
                for pos, val in enumerate(applies.get(field, []) or []):
                    lines.append(
                        f"INSERT INTO rules.{table} (rule_id, {col}, position) VALUES ("
                        f"{q(rule['id'])}, {q(val)}, {pos});"
                    )

        for seq, ver in enumerate(data.get("version", [])):
            lines.append(_changelog_row("category", cat["id"], ver, seq))
        lines.append("")

    # --- роли и паки ---
    seen_roles = set()
    for path in sorted(glob.glob(os.path.join(RULES_ROLES, "*", "*.json"))):
        data = json.load(open(path, encoding="utf-8"))
        role = data["role"]
        role_id = os.path.basename(os.path.dirname(path))
        pack_key = os.path.splitext(os.path.basename(path))[0]

        if role_id not in seen_roles:
            seen_roles.add(role_id)
            lines.append(
                "INSERT INTO rules.role (id, name) VALUES ("
                f"{q(role_id)}, {q(role['name'])}) ON CONFLICT (id) DO NOTHING;"
            )

        # пак + дети — в DO-блоке, т.к. role_pack.id = BIGSERIAL.
        body = [
            f"-- role pack {role_id}/{pack_key}",
            "DO $$ DECLARE v_pack BIGINT; BEGIN",
            "  INSERT INTO rules.role_pack (role_id, pack_key, name, seniority, experience, "
            "description, positioning) VALUES ("
            f"{q(role_id)}, {q(pack_key)}, {q(role['name'])}, {q(role.get('seniority', '*'))}, "
            f"{q(role.get('experience'))}, {q(role.get('description'))}, {q(data.get('positioning'))}) "
            "RETURNING id INTO v_pack;",
        ]
        for group, items in (data.get("plausible_stack") or {}).items():
            for pos, item in enumerate(items):
                body.append(
                    "  INSERT INTO rules.role_pack_stack (pack_id, stack_group, item, position) "
                    f"VALUES (v_pack, {q(group)}, {q(item)}, {pos});"
                )
        for table, field in (
            ("role_pack_archetype", "achievement_archetypes"),
            ("role_pack_specific", "role_specifics"),
            ("role_pack_red_flag", "red_flags"),
        ):
            for pos, text in enumerate(data.get(field, []) or []):
                body.append(
                    f"  INSERT INTO rules.{table} (pack_id, text, position) "
                    f"VALUES (v_pack, {q(text)}, {pos});"
                )
        for pos, ex in enumerate(data.get("about_examples", []) or []):
            body.append(
                "  INSERT INTO rules.role_pack_about_example (pack_id, bad, good, position) "
                f"VALUES (v_pack, {q(ex.get('bad'))}, {q(ex.get('good'))}, {pos});"
            )
        body.append("END $$;")
        lines.extend(body)

        for seq, ver in enumerate(data.get("version", [])):
            lines.append(_changelog_row("role_pack", f"{role_id}/{pack_key}", ver, seq))
        lines.append("")

    return "\n".join(lines)


def _changelog_row(entity_type, entity_key, ver, seq):
    return (
        "INSERT INTO rules.changelog (entity_type, entity_key, version, released_on, task, "
        "agent, model, changes, seq) VALUES ("
        f"{q(entity_type)}, {q(entity_key)}, {q(ver.get('version'))}, {date_lit(ver.get('date'))}, "
        f"{q(ver.get('task'))}, {q(ver.get('agent'))}, {q(ver.get('model'))}, {q(ver.get('changes'))}, {seq});"
    )


# =============================================================================
# Домен resume
# =============================================================================

def gen_resume():
    data = json.load(open(RESUME_FILE, encoding="utf-8"))
    meta = data["meta"]
    p = data["personal"]
    c = p.get("contacts", {})
    loc = p.get("location", {})
    dp = data.get("desired_position", {})
    about = data.get("about", {})

    slug = meta["candidate_slug"]
    fname = os.path.splitext(os.path.basename(RESUME_FILE))[0]
    version_label = fname.split("_", 1)[0]
    prefix = f"{version_label}_resume_{slug}"
    variant = fname[len(prefix):].lstrip("_") or None

    out = [HEADER.format(src=os.path.relpath(RESUME_FILE, REPO))]
    out.append(
        "INSERT INTO resume.candidate (slug, full_name) VALUES ("
        f"{q(slug)}, {q(p['full_name'])}) ON CONFLICT (slug) DO NOTHING;\n"
    )

    out.append("DO $$ DECLARE v_resume BIGINT; v_exp BIGINT; v_proj BIGINT; BEGIN")
    out.append(
        "  INSERT INTO resume.resume (candidate_slug, version_label, variant, schema_version, "
        "source_format, parsed_at, target_role, full_name, gender, age, birth_date, phone, email, "
        "telegram, city, metro, citizenship, work_permit, relocation, business_trips, desired_title, "
        "desired_work_format, desired_commute_time, about_summary, about_motivation, about_extra_contacts) VALUES ("
        f"{q(slug)}, {q(version_label)}, {q(variant)}, {q(meta.get('schema_version'))}, "
        f"{q(meta.get('source_format'))}, {ts_lit(meta.get('parsed_at'))}, {q(meta.get('target_role'))}, "
        f"{q(p['full_name'])}, {q(p.get('gender'))}, {num(p.get('age'))}, {date_lit(p.get('birth_date'))}, "
        f"{q(c.get('phone'))}, {q(c.get('email'))}, {q(c.get('telegram'))}, {q(loc.get('city'))}, "
        f"{q(loc.get('metro'))}, {q(p.get('citizenship'))}, {q(p.get('work_permit'))}, "
        f"{q(p.get('relocation'))}, {q(p.get('business_trips'))}, {q(dp.get('title'))}, "
        f"{q(dp.get('work_format'))}, {q(dp.get('commute_time'))}, {q(about.get('summary'))}, "
        f"{q(about.get('motivation'))}, {q(about.get('extra_contacts'))}) RETURNING id INTO v_resume;"
    )

    for pos, val in enumerate(c.get("other", []) or []):
        out.append(f"  INSERT INTO resume.contact_other (resume_id, value, position) VALUES (v_resume, {q(val)}, {pos});")
    for pos, val in enumerate(dp.get("specializations", []) or []):
        out.append(f"  INSERT INTO resume.resume_specialization (resume_id, value, position) VALUES (v_resume, {q(val)}, {pos});")
    for pos, val in enumerate(dp.get("employment_type", []) or []):
        out.append(f"  INSERT INTO resume.resume_employment_type (resume_id, value, position) VALUES (v_resume, {q(val)}, {pos});")

    for eord, exp in enumerate(data.get("experience", [])):
        per = exp.get("period", {})
        out.append(
            "  INSERT INTO resume.experience (resume_id, company, industry, period_start, period_end, "
            "duration_months, position, ord) VALUES (v_resume, "
            f"{q(exp.get('company'))}, {q(exp.get('industry'))}, {q(per.get('start'))}, "
            f"{q(per.get('end'))}, {num(per.get('duration_months'))}, {q(exp.get('position'))}, {eord}) "
            "RETURNING id INTO v_exp;"
        )
        for pord, proj in enumerate(exp.get("projects", [])):
            out.append(
                "  INSERT INTO resume.project (experience_id, name, description, contractor, ord) "
                f"VALUES (v_exp, {q(proj.get('name'))}, {q(proj.get('description'))}, "
                f"{q(proj.get('contractor'))}, {pord}) RETURNING id INTO v_proj;"
            )
            for pos, ach in enumerate(proj.get("achievements", []) or []):
                out.append(f"  INSERT INTO resume.project_achievement (project_id, text, position) VALUES (v_proj, {q(ach)}, {pos});")
            for pos, tech in enumerate(proj.get("technologies", []) or []):
                out.append(f"  INSERT INTO resume.project_technology (project_id, technology, position) VALUES (v_proj, {q(tech)}, {pos});")

    for eord, edu in enumerate(data.get("education", [])):
        out.append(
            "  INSERT INTO resume.education (resume_id, level, institution, graduation_year, specialty, ord) "
            f"VALUES (v_resume, {q(edu.get('level'))}, {q(edu.get('institution'))}, "
            f"{num(edu.get('graduation_year'))}, {q(edu.get('specialty'))}, {eord});"
        )

    skills = data.get("skills", {})
    for pos, lang in enumerate(skills.get("languages", []) or []):
        out.append(f"  INSERT INTO resume.language (resume_id, language, level, position) VALUES (v_resume, {q(lang.get('language'))}, {q(lang.get('level'))}, {pos});")
    for pos, sk in enumerate(skills.get("professional", []) or []):
        out.append(f"  INSERT INTO resume.skill (resume_id, skill, position) VALUES (v_resume, {q(sk)}, {pos});")

    out.append("END $$;")
    return "\n".join(out)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "rules_seed.sql"), "w", encoding="utf-8") as f:
        f.write(gen_rules())
    with open(os.path.join(OUT_DIR, "resume_seed.sql"), "w", encoding="utf-8") as f:
        f.write(gen_resume())
    print("generated: docs/db/seed/rules_seed.sql, docs/db/seed/resume_seed.sql")


if __name__ == "__main__":
    main()

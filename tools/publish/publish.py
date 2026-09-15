#!/usr/bin/env python3
"""Публикация канонического резюме на hh: маппинг канон→hh и отправка через живой контекст.

Оркестратор фичи публикации. Берёт каноническое резюме (tools/resume/schema.json), через
Playwright-driven клиент (`hh_client.py`) резолвит справочники hh (роль, работодатель) и
собирает тела запросов (`mapping.py`) по форме из разведки
(`docs/integrations/hh/resume-api.md`). Правит блоки существующего резюме hh по его hash.

Безопасность (публикация — необратимое внешнее действие):
  - **dry-run по умолчанию**: резолвит справочники (только чтение) и печатает собранные
    payload'ы, НИЧЕГО не отправляя;
  - `--apply` — отправить точечные правки блоков (о себе, формат работы, фото);
  - `--publish` — дополнительно выставить видимость «всем работодателям» (аналог публикации);
  - **опыт (`profile.experience`) в этой версии — только preview**: он общий для всех резюме
    соискателя, и его запись требует слияния всего списка профиля (иначе риск отвязать опыт
    от других резюме). Здесь опыт показывается, но не отправляется — см. README.

Пример:
    python3 tools/publish/publish.py output/resumes/<resume>.json --resume-hash <hash>          # dry-run
    python3 tools/publish/publish.py output/resumes/<resume>.json --resume-hash <hash> --apply
    python3 tools/publish/publish.py output/resumes/<resume>.json --resume-hash <hash> \
        --apply --publish --photo-id 198671182
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from datetime import datetime

import mapping
from hh_client import HhClient, SESSION_FILE, SHARD_HOST, SITE_HOST

logger = logging.getLogger("publish")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_OUT_DIR = os.path.join(ROOT, "output", "publish")


# Сеньорити-токены: в заголовок они входят, но для резолва профессиональной роли мешают
# (в справочнике профессий нет «Middle …»), поэтому перед запросом их снимаем.
_SENIORITY = ("junior", "middle", "senior", "lead", "teamlead", "team lead", "principal", "intern",
              "джуниор", "миддл", "мидл", "синьор", "сеньор", "сениор", "лид", "тимлид", "стажёр",
              "стажер", "младший", "старший", "ведущий", "главный")


def _strip_seniority(title: str) -> str:
    # Сеньорити может стоять в любой позиции заголовка («Golang-разработчик Middle»,
    # «Middle Golang-разработчик»), поэтому снимаем такие токены отовсюду, а не только слева.
    words = [w for w in title.split() if w.strip(",").lower() not in _SENIORITY]
    return " ".join(words) or title


def _strip_parenthetical(title: str) -> str:
    # Уточнение стека в скобках («… (Node.js / React)») справочник профессий не находит —
    # для резолва роли оно мешает так же, как сеньорити; в заголовок резюме оно остаётся.
    return re.sub(r"\s*\([^)]*\)", "", title).strip() or title


def _role_query(resume: dict) -> str | None:
    dp = resume.get("desired_position") or {}
    if dp.get("title"):
        return _strip_seniority(_strip_parenthetical(dp["title"]))
    exp = resume.get("experience") or []
    return exp[0].get("position") if exp else None


def build_plan(resume: dict, client: HhClient | None, *, resume_hash: str,
               photo_id: int | None, want_publish: bool) -> dict:
    """Собирает план публикации: резолв справочников + тела запросов по блокам.

    client=None → офлайн-режим маппинга без резолва (роль/компании не разрешаются).
    """
    role_id = None
    if client:
        rq = _role_query(resume)
        if rq:
            role_id = client.resolve_role(rq)
            logger.info("Роль %r → professionalRole id=%s", rq, role_id)

    blocks: dict[str, dict] = {
        "about": mapping.build_about(resume),
        "jobinfo": mapping.build_jobinfo(resume, professional_role_id=role_id),
    }
    if photo_id is not None:
        blocks["photo"] = mapping.build_photo(resume_hash, photo_id)
    if want_publish:
        blocks["visibility"] = mapping.build_visibility()

    # Опыт — только preview (см. модульный docstring): резолвим компании для наглядности.
    experience_preview = []
    for exp in resume.get("experience") or []:
        company = None
        if client and exp.get("company"):
            company = client.resolve_company(exp["company"])
            logger.info("Компания %r → %s", exp["company"],
                        f"id={company.get('id')} ({company.get('text')})" if company else "не найдена в справочнике")
        experience_preview.append(
            mapping.build_experience_entry(exp, resume_hash=resume_hash, company=company))

    return {
        "resume_hash": resume_hash,
        "resolved": {"professional_role_id": role_id},
        "blocks": blocks,
        "experience_preview": experience_preview,
    }


def apply_plan(client: HhClient, plan: dict, *, want_publish: bool) -> dict:
    """Отправляет точечные правки блоков. Опыт не отправляется (preview-only)."""
    results: dict[str, dict] = {}
    rh = plan["resume_hash"]
    blocks = plan["blocks"]

    # Порядок: контент → фото → (в самом конце) видимость.
    if "about" in blocks:
        results["about"] = client.partial_edit(rh, blocks["about"])
    if "jobinfo" in blocks:
        results["jobinfo"] = client.partial_edit(rh, blocks["jobinfo"])
    if "photo" in blocks:
        results["photo"] = client.update_photo(blocks["photo"])
    if want_publish and "visibility" in blocks:
        results["visibility"] = client.partial_edit(rh, blocks["visibility"])
    return results


def resume_state(apply_results: dict) -> dict | None:
    """Извлекает реальное состояние резюме из ответов apply (а не просто HTTP 200).

    hh на partial-edit возвращает `resume._attributes` с фактическим статусом: опубликовано
    ли (`hasPublicVisibility`), можно ли публиковать сейчас (`canPublishOrUpdate`, кулдаун
    `nextPublishAt`), готовность (`publishState`, `percent`). Ошибку hh часто отдаёт телом
    при HTTP 200 (`@code=400`), поэтому статус читаем из тела, а не из кода ответа.
    """
    for r in reversed(list(apply_results.values())):
        body = r.get("body") if isinstance(r, dict) else None
        attrs = (body or {}).get("resume", {}).get("_attributes") if isinstance(body, dict) else None
        if attrs:
            return {k: attrs.get(k) for k in (
                "status", "publishState", "percent", "canPublishOrUpdate",
                "hasPublicVisibility", "isSearchable", "nextPublishAt")}
    return None


def build_create_plan(resume: dict, client: HhClient | None, *, photo_id: int | None,
                      want_publish: bool) -> dict:
    """План создания резюме с нуля: create + экраны update + partial-edit блоки.

    Порядок повторяет мастер hh (разведка): create(роль,заголовок) → common(личное) →
    educations → keyskills → experience → «о себе»/формат/фото → видимость. Опыт здесь
    отправляется штатно (это создание нового резюме — своей общей записи ещё нет).
    """
    role_id = None
    companies = {}
    if client:
        rq = _role_query(resume)
        if rq:
            role_id = client.resolve_role(rq)
            logger.info("Роль %r → professionalRole id=%s", rq, role_id)
        for exp in resume.get("experience") or []:
            if exp.get("company"):
                companies[exp["company"]] = client.resolve_company(exp["company"])

    # Опыт: записи профиля (компании разрешены выше). resume_hash подставится после create.
    exp_entries = [mapping.build_experience_entry(e, resume_hash="<from-create>",
                   company=companies.get(e.get("company"))) for e in resume.get("experience") or []]

    steps: list[dict] = [
        {"name": "create", "host": SHARD_HOST, "path": "/profile/shards/resume/create",
         "body": mapping.build_create(resume, professional_role_id=role_id)},
        {"name": "common", "host": SHARD_HOST, "path": "/profile/shards/resume/update",
         "body": mapping.build_common(resume)},
        {"name": "educations", "host": SHARD_HOST, "path": "/profile/shards/resume/update",
         "body": mapping.build_education(resume)},
        {"name": "keyskills", "host": SHARD_HOST, "path": "/profile/shards/resume/update",
         "body": mapping.build_keyskills(resume)},
        # skill_levels: тело строится при отправке из ответа keyskills (нужны skill_id).
        {"name": "skill_levels", "host": SHARD_HOST, "path": "/profile/shards/resume/update",
         "body": {"currentScreenId": "skill_levels", "_note": "userSkillLevels из ответа keyskills (все → продвинутый)"}},
        {"name": "experience", "host": SHARD_HOST, "path": "/profile/shards/resume/update",
         "body": {"currentScreenId": "experience", "resume": {}, "profile": {"experience": exp_entries}}},
        {"name": "about", "host": SITE_HOST, "path": "PARTIAL", "body": mapping.build_about(resume)},
        {"name": "jobinfo", "host": SITE_HOST, "path": "PARTIAL",
         "body": mapping.build_jobinfo(resume, professional_role_id=role_id)},
    ]
    if photo_id is not None:
        steps.append({"name": "photo", "host": SHARD_HOST, "path": "/profile/shards/resume/update_resumes",
                      "body": {"items": [{"resumeHash": "<from-create>", "photo": [photo_id]}]}})
    if want_publish:
        steps.append({"name": "visibility", "host": SITE_HOST, "path": "PARTIAL", "body": mapping.build_visibility()})

    return {"mode": "create", "resolved": {"professional_role_id": role_id}, "steps": steps,
            "coverage": _coverage(resume, photo_id)}


def _coverage(resume: dict, photo_id: int | None) -> dict:
    """Проверка полноты: чтобы не публиковать резюме кусками (корень бага франкенштейна)."""
    skills = (resume.get("skills") or {}).get("professional") or []
    return {
        "keySkills": bool(skills),
        "experience": bool(resume.get("experience")),
        "about": bool((resume.get("about") or {}).get("summary")),
        "photo": photo_id is not None,
        "title": bool((resume.get("desired_position") or {}).get("title")),
    }


def execute_create(client: HhClient, plan: dict, *, want_publish: bool) -> dict:
    """Выполняет конвейер создания вживую: create → hash → экраны → partial-edit."""
    results: dict = {}
    rh: str | None = None
    skill_ids: list[int] = []
    existing_exp: list = []   # опыт профиля ДРУГИХ резюме — сохраняем, чтобы не затереть (HHP-004)
    existing_edu: list = []
    for step in plan["steps"]:
        name, body = step["name"], dict(step["body"])
        if name == "create":
            r = client.post_json(step["host"], step["path"], body)
            rh = _extract_hash(r)
            results[name] = {"_status": r.get("_status"), "resume_hash": rh}
            if not rh:
                logger.error("create не вернул hash — прерываю конвейер."); break
            existing_exp, existing_edu = _profile_lists(r)
            logger.info("Резюме создано, hash=%s. В профиле уже опыта: %d, образования: %d (сохраняю).",
                        rh, len(existing_exp), len(existing_edu))
            continue
        if rh is None:
            break
        if name == "visibility" and not want_publish:
            continue
        # Образование — профильный endpoint, без привязки к hash резюме.
        if step["path"].endswith("profile/update"):
            results[name] = client.post_json(step["host"], step["path"], body)
            continue
        # skill_levels: тело строим из id навыков, вернувшихся в ответе keyskills.
        if name == "skill_levels":
            if not skill_ids:
                logger.warning("skill_levels: нет id навыков из ответа keyskills — пропускаю "
                               "(резюме может не завершиться и не опубликоваться).")
                continue
            body = mapping.build_skill_levels(skill_ids)
            body["resumeHash"] = rh
            results[name] = client.post_json(step["host"], step["path"], body)
            logger.info("Уровни навыков: %d навыков → продвинутый", len(skill_ids))
            continue
        # Подставляем hash созданного резюме в тела update/experience/photo.
        if step["path"].endswith("resume/update"):
            body["resumeHash"] = rh
            # Опыт и образование — сущности профиля, общие для всех резюме. Привязываем свои
            # записи к этому резюме (resumes[]) и ДОБАВЛЯЕМ к уже существующим в профиле, а не
            # заменяем список — иначе у других резюме пропадёт опыт/образование (HHP-004).
            if name == "experience":
                new = body.get("profile", {}).get("experience", [])
                for e in new:
                    e["resumes"] = [{"hash": rh}]
                body["profile"]["experience"] = existing_exp + new
            if name == "educations":
                new = body.get("profile", {}).get("primaryEducation", [])
                for e in new:
                    e["resumes"] = [{"hash": rh}]
                body["profile"]["primaryEducation"] = existing_edu + new
            results[name] = client.post_json(step["host"], step["path"], body)
            if name == "keyskills":
                skill_ids = mapping.advanced_skill_ids(results[name])
                logger.info("keyskills сохранены, распознано навыков с id: %d", len(skill_ids))
        elif name == "photo":
            for it in body.get("items", []):
                it["resumeHash"] = rh
            results[name] = client.update_photo(body)
        elif step["path"] == "PARTIAL":
            results[name] = client.partial_edit(rh, body)
    return results


def _extract_hash(create_resp: dict) -> str | None:
    body = create_resp.get("body") if isinstance(create_resp, dict) else None
    if isinstance(body, dict):
        attrs = (body.get("resume") or {}).get("_attributes") or {}
        return attrs.get("hash")
    return None


def _profile_lists(resp: dict) -> tuple[list, list]:
    """Существующие опыт и образование профиля из ответа create/update (`profile.fields.*`).

    hh возвращает полный текущий список опыта/образования профиля (с id и `resumes[]`) —
    его нужно сохранить и дополнить своими записями, иначе другие резюме потеряют данные.
    """
    body = resp.get("body") if isinstance(resp, dict) else None
    fields = ((body or {}).get("profile") or {}).get("fields") or {} if isinstance(body, dict) else {}
    exp = fields.get("experience") or []
    edu = fields.get("primaryEducation") or []
    return (exp if isinstance(exp, list) else []), (edu if isinstance(edu, list) else [])


# Поля, обязательные для полной публикации (гейт покрытия против «франкенштейна»).
_REQUIRED_COVERAGE = ("title", "keySkills", "experience", "about", "photo")


def _publish_ready(coverage: dict) -> bool:
    return all(coverage.get(k) for k in _REQUIRED_COVERAGE)


def _missing(coverage: dict) -> list[str]:
    return [k for k in _REQUIRED_COVERAGE if not coverage.get(k)]


def _log_coverage(coverage: dict) -> None:
    logger.info("Покрытие резюме: %s", ", ".join(
        f"{k}={'✓' if coverage.get(k) else '—'}" for k in _REQUIRED_COVERAGE))


def _report_apply(report: dict, results: dict, want_publish: bool) -> None:
    """Записывает результаты отправки, проверяя тело (hh отдаёт ошибку при HTTP 200)."""
    report["apply_results"] = results
    for name, r in results.items():
        body = r.get("body") if isinstance(r, dict) else {}
        err = body.get("errors") or body.get("error") if isinstance(body, dict) else None
        if err or (isinstance(body, dict) and body.get("@code", 200) >= 400):
            logger.warning("Блок %s отклонён hh: %s", name, str(err or body)[:200])
    state = resume_state(results)
    report["resume_state"] = state
    if state:
        logger.info("Состояние резюме: status=%s publishState=%s percent=%s видимо=%s можно_публиковать=%s",
                    state.get("status"), state.get("publishState"), state.get("percent"),
                    state.get("hasPublicVisibility"), state.get("canPublishOrUpdate"))
        if want_publish and not state.get("hasPublicVisibility"):
            logger.warning("Резюме НЕ стало публичным (status=%s): выставление accessType не активирует "
                           "черновик — нужен отдельный шаг активации (пока не реализован), "
                           "canPublishOrUpdate=%s.", state.get("status"), state.get("canPublishOrUpdate"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Публикация канонического резюме на hh (dry-run по умолчанию).")
    parser.add_argument("resume", help="Путь к каноническому резюме (JSON)")
    parser.add_argument("--resume-hash", default=None,
                        help="Hash существующего резюме hh для правки; если не задан — резюме создаётся с нуля")
    parser.add_argument("--photo-id", type=int, default=_env_int("HH_PHOTO_ID"),
                        help="Id уже загруженного фото (обязательно для полной публикации); env HH_PHOTO_ID")
    parser.add_argument("--apply", action="store_true",
                        help="Отправить правки блоков (без него — dry-run)")
    parser.add_argument("--publish", action="store_true",
                        help="Выставить видимость «всем работодателям» (аналог публикации)")
    parser.add_argument("--session", default=SESSION_FILE, help="Файл сессии hh (storage_state)")
    parser.add_argument("--no-headless", action="store_true", help="Показать окно браузера")
    parser.add_argument("--offline", action="store_true",
                        help="Маппинг без сети: не резолвить справочники и не отправлять")
    parser.add_argument("-o", "--out", help="Файл для сохранения плана/отчёта (JSON)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)

    with open(args.resume, encoding="utf-8") as fh:
        resume = json.load(fh)

    create_mode = not args.resume_hash
    report: dict = {
        "generated_at": datetime.now().strftime("%Y%m%d%H%M%S"),
        "mode": "offline" if args.offline else ("apply" if args.apply else "dry-run"),
        "kind": "create" if create_mode else "edit",
        "publish_visibility": bool(args.publish),
    }

    def _build(client):
        if create_mode:
            return build_create_plan(resume, client, photo_id=args.photo_id, want_publish=args.publish)
        return build_plan(resume, client, resume_hash=args.resume_hash,
                          photo_id=args.photo_id, want_publish=args.publish)

    try:
        if args.offline:
            report["plan"] = _build(None)
        else:
            with HhClient(session_file=args.session, headless=not args.no_headless) as client:
                plan = _build(client)
                report["plan"] = plan
                if create_mode:
                    _log_coverage(plan["coverage"])
                if not args.apply:
                    logger.info("dry-run: план собран, запросы НЕ отправлены. Для отправки — --apply.")
                elif create_mode:
                    want_pub = args.publish
                    if want_pub and not _publish_ready(plan["coverage"]):
                        logger.error("Гейт покрытия: резюме неполное (нет %s) — создаю, но видимость "
                                     "НЕ выставляю. Дополни резюме и повтори.", _missing(plan["coverage"]))
                        want_pub = False
                    _report_apply(report, execute_create(client, plan, want_publish=want_pub), want_pub)
                else:
                    if args.publish and not args.photo_id:
                        logger.warning("Фото не задано (--photo-id), а оно обязательно для видимого резюме.")
                    _report_apply(report, apply_plan(client, plan, want_publish=args.publish), args.publish)
    except Exception as e:  # noqa: BLE001
        logger.error("Публикация прервана: %s", e)
        return 1

    payload = json.dumps(report, ensure_ascii=False, indent=2)
    out = args.out
    if not out:
        os.makedirs(DEFAULT_OUT_DIR, exist_ok=True)
        slug = (resume.get("meta") or {}).get("candidate_slug") or "resume"
        out = os.path.join(DEFAULT_OUT_DIR, f"Publish{report['generated_at']}_{slug}.json")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(payload + "\n")
    logger.info("План/отчёт: %s (режим: %s)", out, report["mode"])
    print(payload)
    return 0


def _env_int(name: str) -> int | None:
    v = os.environ.get(name)
    try:
        return int(v) if v else None
    except ValueError:
        return None


if __name__ == "__main__":
    raise SystemExit(main())

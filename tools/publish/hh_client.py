#!/usr/bin/env python3
"""Playwright-driven клиент API резюме hh: запросы из контекста браузера под сессией.

Повторяет вызовы, снятые в разведке (`docs/integrations/hh/resume-api.md`), но не
кликами по UI, а прямыми запросами через `context.request` живого браузерного контекста:
cookie сессии уходят автоматически, а заголовок `x-xsrftoken` берётся из cookie `_xsrf`
(подтверждено разведкой). Так клиент устойчив к антиботу (запрос идёт из настоящего
контекста), но не зависит от вёрстки форм.

Хосты (из разведки):
  - шарды мастера/справочников: `resume-profile-front.hh.ru` (`/profile/shards/*`);
  - правка блоков существующего резюме: основной сайт `hh.ru` (`/applicant/resume/edit`).

Клиент выполняет только точечные, документированные запросы. Он не выдумывает
идентификаторы: резолверы возвращают то, что отдал справочник hh, или None.
"""

from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import quote

logger = logging.getLogger("publish.client")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_SESSION = os.path.join(ROOT, "secrets", "hh_session.json")
SESSION_FILE = os.environ.get("HH_SESSION_FILE", DEFAULT_SESSION)

SHARD_HOST = "https://resume-profile-front.hh.ru"
SITE_HOST = "https://hh.ru"

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
_STEALTH_JS = "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"


class HhClient:
    """Обёртка над живым контекстом Playwright для запросов к API резюме hh."""

    def __init__(self, *, session_file: str = SESSION_FILE, headless: bool = True):
        if not (session_file and os.path.exists(session_file)):
            raise RuntimeError(
                f"Сессия hh не найдена ({session_file}). Войди через `make hh-recon` "
                "(ручной логин) или `make login` и повтори.")
        self._session_file = session_file
        self._headless = headless
        self._pw = None
        self._browser = None
        self._context = None
        self._xsrf: str | None = None

    def __enter__(self) -> "HhClient":
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=self._headless,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox",
                  "--disable-dev-shm-usage"],
        )
        self._context = self._browser.new_context(
            storage_state=self._session_file, user_agent=_UA, locale="ru-RU",
            timezone_id="Europe/Moscow", viewport={"width": 1440, "height": 900},
        )
        self._context.add_init_script(_STEALTH_JS)
        self._xsrf = self._read_xsrf()
        if not self._xsrf:
            logger.warning("cookie _xsrf не найдена — POST-запросы, вероятно, отклонит CSRF-защита. "
                           "Обнови сессию (ручной логин).")
        return self

    def __exit__(self, *exc) -> None:
        for closer in (self._context, self._browser):
            try:
                if closer:
                    closer.close()
            except Exception:
                pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass

    def _read_xsrf(self) -> str | None:
        for c in self._context.cookies():
            if c.get("name") == "_xsrf":
                return c.get("value")
        return None

    def _headers(self, host: str) -> dict:
        h = {
            "x-xsrftoken": self._xsrf or "",
            "x-requested-with": "XMLHttpRequest",
            "accept": "application/json",
            "origin": host,
            "referer": host + "/",
        }
        return h

    # --- Низкоуровневые запросы -------------------------------------------------

    def get_json(self, host: str, path: str) -> Any:
        resp = self._context.request.get(host + path, headers=self._headers(host))
        return self._json(resp)

    def post_json(self, host: str, path: str, payload: dict) -> Any:
        resp = self._context.request.post(
            host + path, headers={**self._headers(host), "content-type": "application/json"},
            data=payload)
        return self._json(resp, status_from=resp)

    @staticmethod
    def _json(resp, status_from=None) -> Any:
        status = resp.status
        try:
            body = resp.json()
        except Exception:
            body = {"_raw": resp.text()[:500]}
        if status >= 400:
            logger.warning("hh ответил %s: %s", status, str(body)[:300])
        return {"_status": status, "body": body}

    # --- Резолверы справочников (только чтение) ---------------------------------

    def resolve_role(self, query: str) -> int | None:
        """Профессиональная роль по названию должности → professionalRole id.

        В саджесте `profession_suggestions` верхний `id` — это id самой подсказки,
        а настоящий код роли лежит во вложенном `professionalRoles[].id` (например,
        подсказка «Golang-разработчик» (id=46) → роль «Программист, разработчик» id=96).
        """
        r = self.get_json(SHARD_HOST, f"/profile/shards/profession_suggestions?query={quote(query)}")
        for it in _items(r["body"]):
            roles = it.get("professionalRoles") or []
            if roles and roles[0].get("id") is not None:
                try:
                    return int(roles[0]["id"])
                except (TypeError, ValueError):
                    continue
        return None

    def resolve_company(self, query: str) -> dict | None:
        """Работодатель из справочника hh по названию → запись саджеста (id, url, area…).

        Возвращает точное совпадение по названию, иначе первый элемент (подсвеченный),
        иначе None. Именно наличие id даёт «подсветку» — привязку к странице работодателя.
        """
        path = f"/profile/shards/autosuggest/multiprefix/v2?q={quote(query)}&d=companies_RU&f=HEADHUNTER"
        r = self.get_json(SHARD_HOST, path)
        items = _items(r["body"])
        if not items:
            return None
        for it in items:
            if _norm(it.get("text")) == _norm(query):
                return it
        return items[0]

    def get_area_by_id(self, area_id: int) -> Any:
        """Проверка территории по id (справочник hh)."""
        return self.get_json(SHARD_HOST, f"/profile/shards/dictionaries/get_area_by_id?area_id={area_id}")

    # --- Пишущие запросы (вызываются оркестратором только при --apply) ----------

    def partial_edit(self, resume_hash: str, payload: dict) -> Any:
        """Сохранить блок существующего резюме (`/applicant/resume/edit`)."""
        path = f"/applicant/resume/edit?resume={resume_hash}&hhtmSource=resume_partial_edit"
        return self.post_json(SITE_HOST, path, payload)

    def resume_update(self, payload: dict) -> Any:
        """Сохранить резюме через мастеровский шард (`/profile/shards/resume/update`)."""
        return self.post_json(SHARD_HOST, "/profile/shards/resume/update", payload)

    def update_photo(self, payload: dict) -> Any:
        """Прикрепить фото (`/profile/shards/resume/update_resumes`)."""
        return self.post_json(SHARD_HOST, "/profile/shards/resume/update_resumes", payload)


def _items(body: Any) -> list[dict]:
    if isinstance(body, dict):
        if isinstance(body.get("items"), list):
            return body["items"]
        for v in body.values():
            if isinstance(v, list):
                return v
    if isinstance(body, list):
        return body
    return []


def _norm(s: Any) -> str:
    return (s or "").strip().lower() if isinstance(s, str) else ""

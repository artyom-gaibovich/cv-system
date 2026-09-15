#!/usr/bin/env python3
"""Разведка API создания резюме на hh: захват сетевого трафика в headful-браузере.

Инструмент разведки (а не публикации): открывает hh под сохранённой сессией соискателя,
а пользователь вручную проходит флоу создания резюме в реальном окне браузера. Скрипт
пишет два артефакта:

  - `<ts>.har`  — полный HTTP-архив сессии (запросы и ответы с телами,
    `record_har_content="embed"`) — источник истины для разбора API;
  - `<ts>.jsonl` — читаемый индекс: по одной записи на XHR/fetch к хостам hh
    (метод, URL, статус, тело запроса, best-effort тело ответа), плюс маркеры
    сегментов флоу — чтобы отделить «добавление опыта» от «автокомплита компании».

Логин. hh капризен к headless-входу (антибот/капча), поэтому логинимся не отдельным
скриптом, а прямо в этом headful-окне руками: скрипт открывает браузер, ждёт, пока ты
войдёшь (телефон/email + код, при необходимости капча), сохраняет свежую сессию
(storage_state) и только потом ведёт разведку. Существующая сессия, если валидна,
подхватывается автоматически и логин пропускается.

Флоу создания резюме нетривиален: опыт работы у hh, предположительно, отдельная
сущность (создаётся и присоединяется к резюме), а при вводе компании часть
работодателей подсвечивается из справочника. Что именно уходит на бэкенд — снимает эта
разведка. По итогам пишется дока `docs/integrations/hh/resume-api.md`.

Модель работы: трафик драйвит человек в окне, скрипт лишь записывает. HAR пишется на
уровне браузера и не зависит от Python-колбэков; JSONL наполняется, пока идёт pump-цикл
событий. Между шагами флоу вводи метку сегмента в терминал — она попадёт в JSONL
разделителем. `done` (или Ctrl-C) — завершить и сохранить.

Требования:
  - Playwright + Chromium (`tools/publish/requirements.txt`, затем `playwright install chromium`);
  - сессия соискателя hh (storage_state) — путь в env `HH_SESSION_FILE`
    (по умолчанию `secrets/hh_session.json`). Если протухла — войдёшь руками в окне,
    свежая сессия перезапишет файл. Значения сессии скрипт не печатает.

Пример:
    python3 tools/publish/capture.py "https://hh.ru/profile/resume/professional_role"
    make hh-recon URL="https://hh.ru/profile/resume/professional_role"
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import sys
import threading
from datetime import datetime
from urllib.parse import urlparse

logger = logging.getLogger("publish.capture")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_SESSION = os.path.join(ROOT, "secrets", "hh_session.json")
SESSION_FILE = os.environ.get("HH_SESSION_FILE", DEFAULT_SESSION)
DEFAULT_OUT_DIR = os.path.join(ROOT, "output", "hh-recon")

# Тот же реалистичный контекст, что и у загрузчика вакансий (tools/vacancy/fetch.py):
# настоящий UA, ru-локаль, московский TZ — снижает шанс капчи на hh.
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
_STEALTH_JS = (
    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
)

# Тела ответов забираем best-effort и только для «текстовых» типов: HAR всё равно
# содержит полную копию, а тянуть base64 картинок в JSONL смысла нет.
_TEXTUAL_CT = ("application/json", "text/", "application/graphql", "application/javascript")
_BODY_LIMIT = 200_000  # байт: не тащить в JSONL гигантские ответы

# Признак завершения ввода в терминале.
_EOF = "\x04"


def _is_hh(url: str) -> bool:
    """Запрос к hh: хост оканчивается на hh.ru (сам сайт, шарды, api)."""
    host = (urlparse(url).hostname or "").lower()
    return host == "hh.ru" or host.endswith(".hh.ru")


class Recorder:
    """Пишет отфильтрованный JSONL по XHR/fetch к hh и маркеры сегментов."""

    def __init__(self, jsonl_path: str):
        self._fh = open(jsonl_path, "w", encoding="utf-8")
        self._lock = threading.Lock()
        self.count = 0

    def _write(self, record: dict) -> None:
        with self._lock:
            self._fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._fh.flush()

    def segment(self, name: str) -> None:
        self._write({"_segment": name, "ts": datetime.now().isoformat(timespec="seconds")})
        logger.info("── сегмент: %s", name)

    def on_request(self, request) -> None:
        if request.resource_type not in ("xhr", "fetch") or not _is_hh(request.url):
            return
        try:
            post_data = request.post_data
        except Exception:
            post_data = None
        self._write({
            "kind": "request",
            "ts": datetime.now().isoformat(timespec="seconds"),
            "method": request.method,
            "url": request.url,
            "resource_type": request.resource_type,
            "post_data": post_data,
        })

    def on_response(self, response) -> None:
        request = response.request
        if request.resource_type not in ("xhr", "fetch") or not _is_hh(response.url):
            return
        ct = (response.headers or {}).get("content-type", "")
        body = None
        if any(t in ct for t in _TEXTUAL_CT):
            try:
                raw = response.body()
                if raw is not None and len(raw) <= _BODY_LIMIT:
                    body = raw.decode("utf-8", errors="replace")
            except Exception:
                body = None  # тело недоступно (редирект/стрим) — HAR его всё равно сохранит
        self._write({
            "kind": "response",
            "ts": datetime.now().isoformat(timespec="seconds"),
            "method": request.method,
            "url": response.url,
            "status": response.status,
            "content_type": ct,
            "body": body,
        })
        self.count += 1

    def close(self) -> None:
        self._fh.close()


def _stdin_reader(q: "queue.Queue[str]") -> None:
    """Читает строки из терминала в фоне: pump-цикл событий не должен блокироваться на input()."""
    for line in sys.stdin:
        q.put(line.rstrip("\n"))
    q.put(_EOF)  # EOF → сигнал завершения


def _pump_until(page, q: "queue.Queue[str]", accept) -> str:
    """Прокачивает события Playwright, пока из терминала не придёт подходящая строка.

    `accept(cmd)` → True завершает ожидание. Возвращает принятую команду (или _EOF).
    Пустые строки и не принятые команды прокидываются в accept как есть.
    """
    while True:
        page.wait_for_timeout(500)  # pump: колбэки sync-API срабатывают во время вызовов
        try:
            line = q.get_nowait()
        except queue.Empty:
            continue
        cmd = line.strip()
        if cmd == _EOF or accept(cmd):
            return cmd


def _login_gate(page, q, context, session_file: str) -> None:
    """Даёт войти вручную в headful-окне и сохраняет свежую сессию (storage_state)."""
    print("=" * 70, file=sys.stderr)
    print("ЛОГИН. Если в окне ты НЕ авторизован — войди вручную: телефон/email + код,", file=sys.stderr)
    print("при необходимости пройди капчу. Дождись, что hh пустил внутрь.", file=sys.stderr)
    print("Когда авторизован (или если уже был залогинен) — набери `go` и Enter.", file=sys.stderr)
    print("=" * 70, file=sys.stderr)
    cmd = _pump_until(page, q, lambda c: c.lower() in ("go", "ok", "ready", "y", ""))
    if cmd == _EOF:
        return
    if session_file:
        try:
            os.makedirs(os.path.dirname(session_file), exist_ok=True)
            context.storage_state(path=session_file)
            logger.info("Свежая сессия сохранена: %s", session_file)
        except Exception as e:  # noqa: BLE001
            logger.warning("Не удалось сохранить сессию (%s) — продолжаю без сохранения.", e)


def capture(url: str, *, session_file: str = SESSION_FILE,
            out_dir: str = DEFAULT_OUT_DIR, fresh: bool = False) -> int:
    """Открывает hh, даёт войти вручную и записывает трафик флоу создания резюме.

    Возвращает код возврата процесса (0 — успех). HAR и JSONL кладутся в out_dir
    с общим таймстемп-именем.
    """
    from playwright.sync_api import sync_playwright

    use_session = bool(session_file) and os.path.exists(session_file) and not fresh
    if fresh and session_file and os.path.exists(session_file):
        logger.info("--fresh: игнорирую существующую сессию, войдёшь заново.")
    elif not use_session:
        logger.info("Сессия не найдена (%s) — войдёшь вручную в окне.", session_file)

    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    har_path = os.path.join(out_dir, f"{ts}.har")
    jsonl_path = os.path.join(out_dir, f"{ts}.jsonl")

    recorder = Recorder(jsonl_path)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,  # разведка — человек ведёт флоу и логинится в реальном окне
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        context = browser.new_context(
            storage_state=session_file if use_session else None,
            user_agent=_UA,
            locale="ru-RU",
            timezone_id="Europe/Moscow",
            viewport={"width": 1440, "height": 900},
            record_har_path=har_path,
            record_har_content="embed",  # тела запросов/ответов внутри HAR
        )
        context.add_init_script(_STEALTH_JS)
        context.on("request", recorder.on_request)
        context.on("response", recorder.on_response)

        page = context.new_page()
        page.set_default_timeout(60000)

        # stdin-ридер поднимаем заранее — он нужен и логин-гейту, и циклу сегментов.
        q: "queue.Queue[str]" = queue.Queue()
        threading.Thread(target=_stdin_reader, args=(q,), daemon=True).start()

        recorder.segment("open")
        try:
            page.goto(url, wait_until="domcontentloaded")
        except Exception as e:  # noqa: BLE001 — навигация best-effort, флоу ведёт человек
            logger.warning("goto не завершился штатно (%s) — окно всё равно открыто.", e)

        try:
            # Ручной логин в headful-окне + сохранение свежей сессии.
            _login_gate(page, q, context, session_file)

            # После логина возвращаемся на целевой шаг мастера уже авторизованными.
            recorder.segment("authorized")
            try:
                page.goto(url, wait_until="domcontentloaded")
            except Exception as e:  # noqa: BLE001
                logger.warning("повторный goto не завершился штатно (%s) — продолжай вручную.", e)

            _print_instructions(har_path, jsonl_path)

            # Цикл сегментов: метка из терминала → разделитель в JSONL; `done` — конец.
            def _seg_accept(cmd: str) -> bool:
                if cmd.lower() in ("done", "q", "quit", "exit"):
                    return True
                if cmd:
                    recorder.segment(cmd)
                else:
                    logger.info("(пустая метка пропущена; введи имя сегмента или `done`)")
                return False

            _pump_until(page, q, _seg_accept)
        except KeyboardInterrupt:
            pass
        finally:
            recorder.segment("close")
            context.close()  # флашит HAR на диск
            browser.close()
            recorder.close()

        logger.info("Готово. HAR: %s", har_path)
        logger.info("JSONL (%d ответов hh): %s", recorder.count, jsonl_path)
    return 0


def _print_instructions(har_path: str, jsonl_path: str) -> None:
    print("=" * 70, file=sys.stderr)
    print("Разведка API создания резюме hh — окно браузера авторизовано.", file=sys.stderr)
    print("Проходи флоу вручную. Перед каждым шагом введи метку сегмента в терминал", file=sys.stderr)
    print("и нажми Enter — она попадёт в JSONL разделителем.", file=sys.stderr)
    print("", file=sys.stderr)
    print("Рекомендуемые метки по шагам:", file=sys.stderr)
    print("  professional-role — выбор профессиональной роли", file=sys.stderr)
    print("  position-area     — должность и город", file=sys.stderr)
    print("  experience-add    — добавление блока опыта (опыт как сущность?)", file=sys.stderr)
    print("  company-suggest   — автокомплит компании (подсветка справочника)", file=sys.stderr)
    print("  skills-suggest    — автокомплит ключевых навыков", file=sys.stderr)
    print("  save-publish      — сохранение черновика / публикация", file=sys.stderr)
    print("", file=sys.stderr)
    print("`done` (или Ctrl-C) — завершить и сохранить артефакты:", file=sys.stderr)
    print(f"  HAR:   {har_path}", file=sys.stderr)
    print(f"  JSONL: {jsonl_path}", file=sys.stderr)
    print("=" * 70, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Разведка API создания резюме hh: захват трафика в headful-браузере.")
    parser.add_argument("url", help="Ссылка на страницу создания резюме hh")
    parser.add_argument("--session", default=SESSION_FILE,
                        help=f"Файл сессии hh (storage_state), по умолчанию {SESSION_FILE}")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR,
                        help=f"Каталог для HAR и JSONL, по умолчанию {DEFAULT_OUT_DIR}")
    parser.add_argument("--fresh", action="store_true",
                        help="Игнорировать существующую сессию и войти заново")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s",
                        stream=sys.stderr)

    try:
        return capture(args.url, session_file=args.session, out_dir=args.out_dir,
                       fresh=args.fresh)
    except Exception as e:  # noqa: BLE001
        logger.error("Разведка прервана: %s", e)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

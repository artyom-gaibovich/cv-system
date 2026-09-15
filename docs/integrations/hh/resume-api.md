# API создания резюме hh (разведка)

Карта HTTP-запросов, которые фронт hh.ru отправляет при создании и заполнении резюме. Документ —
результат разведки инструментом [`tools/publish/capture.py`](../../../tools/publish/README.md):
срез внутреннего API сайта на дату разведки, основа для будущего клиента публикации.

---

## Навигация

- [Статус документа](#статус-документа)
- [Авторизация и общие заголовки](#авторизация-и-общие-заголовки)
- [Модель данных: черновик, профиль, опыт](#модель-данных-черновик-профиль-опыт)
- [Сегмент: открытие и черновик](#сегмент-открытие-и-черновик)
- [Сегмент: должность и город](#сегмент-должность-и-город)
- [Сегмент: опыт работы](#сегмент-опыт-работы)
- [Сегмент: автокомплит компании](#сегмент-автокомплит-компании)
- [Сегмент: ключевые навыки](#сегмент-ключевые-навыки)
- [Сегмент: сохранение и публикация](#сегмент-сохранение-и-публикация)
- [Правка существующего резюме (partial edit)](#правка-существующего-резюме-partial-edit)
- [Маппинг: канон резюме → API hh](#маппинг-канон-резюме--api-hh)
- [Модель состояния публикации](#модель-состояния-публикации)
- [Открытые вопросы и следующий шаг](#открытые-вопросы-и-следующий-шаг)
- [Версионирование](#версионирование)

---

## Статус документа

Разведка проведена **2026-09-14** на живом флоу создания резюме (сегменты: `professional-role`,
`position-area`, `skills-suggest`, `experience-add`, `company-suggest`, `save-publish`). Артефакты —
`output/hh-recon/20260914222247.{har,jsonl}` (в git не попадают, содержат секреты сессии).

> **Внимание:** внутренний API сайта hh не документирован публично и может меняться — здесь зафиксирован
> срез на дату разведки. Значения токенов и куки в документ не переносятся: только имена заголовков и
> форма полезной нагрузки.

---

## Авторизация и общие заголовки

Все запросы резюме идут на отдельный фронт-шард, а не на `hh.ru`.

| Параметр | Значение |
|----------|----------|
| Хост шардов (мастер создания) | `resume-profile-front.hh.ru` — `/profile/shards/*` |
| Хост основного сайта (правка резюме) | `hh.ru` (может быть региональное зеркало, напр. `chita.hh.ru`) — `/applicant/resume/edit`, `/resume/edit/*` |
| Транспорт | HTTP/2, `content-type: application/json` (для POST) |
| Cookie-сессия | заголовок `cookie` — сессия соискателя (в т.ч. `hhtoken`), ставится входом на hh |
| CSRF | заголовок `x-xsrftoken` — обязателен для POST (значение фронт берёт из своей сессии/страницы) |
| Маркер AJAX | заголовок `x-requested-with` |
| Трекинг | `x-hhtmfrom`, `x-hhtmfromlabel`, `x-hhtmsource`, `x-hhtmsourcelabel` (аналитика, повторяют query) |

Отдельно фон, **не относящийся к API резюме** (отфильтровать при разборе): `/api/fl?...` — антибот-фингерпринт
(Group-IB), `/api/607/envelope` — Sentry, `/pv` — счётчик, `/chatik/*` — чат, `/shards/vacancies_of_the_day`.

---

## Модель данных: черновик, профиль, опыт

Три сущности, которые важно различать для клиента публикации:

- **Резюме (черновик)** адресуется хэшем (`resumeHash`, например `28078870ff111afd460039ed1f754a546e7658`).
  Создаётся `resume/create`, дозаполняется `resume/update` по «экранам» (`currentScreenId`).
- **Профиль** — контейнер общих данных соискателя. Опыт работы живёт именно здесь: `profile.experience[]`.
- **Опыт работы — сущность уровня профиля, общая для нескольких резюме.** У каждой записи есть свой `id` и
  массив **`resumes: [{hash}]`** — список резюме, к которым опыт присоединён. Присоединение опыта к резюме =
  добавление хэша резюме в `resumes`; отвязка = удаление хэша. Это подтверждает наблюдение из UI: в модалке
  создания опыта есть блок «связанные резюме», и снятие чекбоксов у существующих записей оставляет их без
  текущего резюме, а новый опыт привязывается только к нему.

Отдельного endpoint «создать опыт» нет — весь опыт (и новый, и правки привязок) уходит в теле
`POST /profile/shards/resume/update` в массиве `profile.experience`.

Образование устроено так же — на уровне профиля: `profile.primaryEducation[]` (высшее) и
`profile.elementaryEducation[]` (среднее), заполняется в мастере, сохраняется тем же `resume/update`.
Блок «О себе», напротив, в мастере не заполняется — это отдельный шаг после создания (см. открытые вопросы).

> **Внимание (потеря данных):** `profile.experience`/`primaryEducation` в теле `resume/update` — это
> **полный список профиля**, а не дельта: что отправил, то и станет списком. Если при создании нового
> резюме отправить только его записи, у ВСЕХ прочих резюме опыт/образование пропадут. Поэтому перед
> отправкой нужно взять текущий список из ответа `resume/create` (`profile.fields.experience` и
> `profile.fields.primaryEducation` — с `id` и `resumes[]`) и **добавить свои записи к нему**, а свои
> привязать к текущему резюме через `resumes:[{hash}]`. Экран educations закрывается только через
> `resume/update` `currentScreenId=educations` (не `profile/update`), запись — с `resumes[]` как у опыта.

---

## Сегмент: открытие и черновик

Метка `open` / `professional-role`. Черновик создаётся на первом экране мастера (выбор роли).

- Endpoint: `POST /profile/shards/resume/create`
- Тело запроса (форма):

```json
{
  "resume": {"professionalRole": ["96"], "title": ["Go разработчик"]},
  "profile": {},
  "currentScreenId": "professional_role",
  "entryPoint": null,
  "additionalProperties": {"anyJob": false},
  "userPrint": {"fingerprintIteration2": "…", "fingerprintSp": "…"}
}
```

- Ответ: при незаполненной роли — `{"errors":[{"field":"professionalRole","code":"REQUIRED",…}]}` (status 200).
  При корректной роли — большой объект `{"nextIncompleteScreenId":"common","screens":[…]}`: описание всех
  экранов мастера, их полей и видимости (`fieldsOptions`), плюс присвоенный `resumeHash`.
- Заметки: `professionalRole` — id из справочника (например `96`), обязателен. `title` — массив строк.
  `userPrint` — антибот-фингерпринт страницы.

---

## Сегмент: должность и город

Метка `position-area`. Данные экрана «Основное» сохраняются через `resume/update`.

- Сохранение: `POST /profile/shards/resume/update` (`currentScreenId: "common"`).
- Справочник территорий: `GET /profile/shards/dictionaries/get_area_by_id?area_id=1` (`1` = Москва) —
  город хранится идентификатором `area`.
- Автокомплит должности/роли: `GET /profile/shards/profession_suggestions?query=<текст>`.
- Телефон: `POST /profile/shards/phone/{get_phone_information,parse_phone}`,
  `GET /profile/shards/phone/{get_default_phone_code,get_allowed_sms_countries}`.
- GET-экран состояния: `GET /profile/resume/common?resume=<hash>`.

---

## Сегмент: опыт работы

Метка `experience-add`. Ключевой сегмент. Создание/правка опыта — в теле `resume/update`, массив
`profile.experience[]`. Подсказки обязанностей подтягиваются отдельным GET.

- Подсказки обязанностей: `GET /profile/shards/duties_suggestions?resume_hash=<hash>&experience_title=<должность>`.
- Сохранение опыта: `POST /profile/shards/resume/update`, поле `profile.experience`.
- Полная форма одной записи опыта (созданная в разведке):

```json
{
  "id": 2108601564,
  "resumes": [{"hash": "8e83ae39ff1118cbfe0039ed1f4d4c34444b6a"}],
  "position": "Fullstack-разработчик",
  "startDate": "2024-11-01",
  "endDate": null,
  "companyId": 3529,
  "employerId": 3529,
  "companyName": "Сбер",
  "companyUrl": "https://rabota.sber.ru/",
  "companyState": "APPROVED",
  "companyAreaId": 1,
  "companyIndustryId": 43,
  "companyIndustries": [647],
  "industries": [{"id": 43, "parentId": null, "children": [{"id": 647, "parentId": 43, "translit": "bank"}]}],
  "description": "Проекты:\n1) СберИндекс – портал открытых экономических данных …",
  "verification": {"status": "NOT_VERIFIED", "canModify": true}
}
```

- `id` — идентификатор сущности опыта (у существующих записей есть; новый получает свой после сохранения).
- `resumes` — привязка к резюме (список хэшей). **Управляет присоединением опыта к резюме.**
- `startDate`/`endDate` — формат `YYYY-MM-DD`; `endDate: null` = по настоящее время.
- `companyId`/`employerId` — заполнены при выборе из справочника; при ручном вводе `null` (см. ниже).
- `description` — свободный текст (переносы `\n`), сюда ложатся проекты/достижения/стек.

---

## Сегмент: автокомплит компании

Метка `company-suggest`. Здесь и кроется «подсветка» — компания из справочника работодателей hh.

- Endpoint: `GET /profile/shards/autosuggest/multiprefix/v2?q=<текст>&d=companies_RU&f=HEADHUNTER`
- Ответ: `{"items": [ … ]}`, первый элемент:

```json
{
  "id": 3529,
  "text": "Сбер",
  "url": "https://rabota.sber.ru/",
  "platform": "HEADHUNTER",
  "logo_url": "/employer-logo-round/6865266.jpeg",
  "logo_urls": {"small": "…", "medium": "…"},
  "industry_id": 43,
  "industries": [{"id": 647, "parentId": 43, "name": "Банк"}],
  "industry": "Финансовый сектор",
  "area_id": 1,
  "area": "Москва",
  "employer…"
}
```

- **Подсвеченная компания = запись справочника работодателей** (`id`, `logo_url`, `platform: HEADHUNTER`).
  Выбор проставляет в запись опыта `companyId`/`employerId`, `companyUrl`, `companyState: "APPROVED"`,
  `companyAreaId`, `companyIndustryId`/`companyIndustries` — то есть привязывает опыт к странице работодателя.
- **Ручной ввод (без выбора из списка):** `companyId`/`employerId` остаются `null`, `companyState: null` —
  такие записи в наблюдении присутствовали (несколько записей профиля с `companyId: null`).
- Гипотеза о влиянии на рейтинг: привязка к работодателю справочника даёт логотип и связь со страницей
  компании (полнее выглядит резюме). Числового подтверждения «рейтинга» в трафике нет — остаётся гипотезой.

---

## Сегмент: ключевые навыки

Метка `skills-suggest`. Автокомплит навыков + сохранение через `resume/update`.

- Автокомплит: `POST /profile/shards/dictionaries/suggest_skills` (тело с префиксом запроса).
- Уровни навыков (экран): `GET /profile/resume/dynamic_screen?screen_name=skill_levels&resume=<hash>`.
- Сохранение: `POST /profile/shards/resume/update`.
- GET-экран состояния: `GET /profile/resume/keyskills?resume=<hash>`.

---

## Сегмент: сохранение и публикация

Метка `save-publish`. Финальное сохранение мастера — `POST /profile/shards/resume/update` с полной формой
(`resumeHash`, `resume`, `profile.experience` с новым опытом). Всплывающее окно в конце к резюме не
относилось (закрыто пользователем).

**Отдельной «публикации» у hh нет** — её роль выполняет видимость резюме (см. раздел ниже, блок
«Видимость»): резюме становится доступным работодателям, когда `accessType` = `clients` и `setkaAccess`
= `everyone`.

---

## Правка существующего резюме (partial edit)

Второй прогон снят на **уже созданном** резюме (`hh.ru/resume/<hash>`). Правки отдельных блоков идут НЕ
через мастеровский `resume/update`, а через отдельный endpoint основного сайта:

- Сохранение блока: `POST /applicant/resume/edit?resume=<hash>&hhtmSource=resume_partial_edit`
  (host `hh.ru`), тело — JSON только с полями редактируемого блока + `userPrint`-фингерпринт.
- Форма блока (GET): `GET /resume/edit/<hash>/{about,position,visibility}` — отдаёт данные экрана.

Формы блоков (тела POST, снятые в разведке):

- **О себе** (метка `about`). Поле называется `skills` (не путать с ключевыми навыками!):

```json
{"skills": ["я пишу бекенд на гоу, мне нравится этот язык…"]}
```

- **Формат работы / должность** (метка `jobinfo`, экран `position`):

```json
{
  "title": ["Go разработчик"],
  "professionalRole": [96],
  "workFormats": ["ON_SITE", "REMOTE", "HYBRID"],
  "employmentForms": ["FULL"],
  "travelTime": ["any"],
  "businessTripReadiness": ["never"],
  "salary": []
}
```

> **Внимание:** `professionalRole` id берётся из саджеста `profession_suggestions` во вложенном
> `items[].professionalRoles[].id` (напр. подсказка «Golang-разработчик» id=46 → роль id=96), а НЕ из
> верхнего `items[].id`. Перечисление `employmentForms`: подтверждён живой отправкой только `FULL`;
> значение `PART` отклонено (`No enum constant ResumeEmploymentForm.PART`), и один неверный код валит
> весь блок jobinfo — константы для частичной/проектной занятости нужно снять отдельно, до тех пор их
> не отправлять. `workFormats` подтверждены: `REMOTE` / `ON_SITE` / `HYBRID`.

- **Видимость** (метка `vidnovsemrabotadatelem` — «видно всем работодателям»):

```json
{"accessType": ["clients"], "setkaAccess": ["everyone"], "hiddenFields": [], "autoHideTime": null}
```

  `accessType` enum: `clients` (всем работодателям) / `whitelist` / `blacklist` / `direct` / `no_one`;
  `setkaAccess` enum: `everyone` / `no_one`. Это **настройка видимости**, а не активация: на черновике
  (`status: new`) выставление `accessType` возвращает HTTP 200, но резюме публичным НЕ становится
  (`hasPublicVisibility: false`) — нужна отдельная активация (см. открытые вопросы).

- **Фото** (метка `photo`, обязательно) — отдельный шард-endpoint, не partial-edit:

```json
POST /profile/shards/resume/update_resumes
{"items": [{"resumeHash": "<hash>", "photo": [198671182]}], "userPrint": {…}}
```

  Фото прикрепляется по числовому `id` уже загруженного в аккаунт снимка (`198671182`). Именно этот вызов —
  выбор существующего фото — и есть нужное действие: загружать новый файл не требуется, если фото в аккаунте
  уже есть. Для этого соискателя всегда используется одно и то же фото — `id 198671182`; клиент публикации
  просто передаёт его в `items[].photo`. Загрузка *нового* файла — отдельный (не снятый) флоу, для штатной
  публикации не нужен.

---

## Маппинг: канон резюме → API hh

Соответствие полей канонической структуры (`tools/resume/schema.json`) полям API hh. В каноне нет
`employer_id`/`area_id`/ссылок на компанию — это интеграционный слой, заполняемый здесь.

| Поле канона | Поле/справочник API hh | Преобразование |
|-------------|------------------------|----------------|
| `desired_position.title` | `resume.title[]` | строка → массив |
| (роль) | `resume.professionalRole[]` | подобрать id через `profession_suggestions` |
| `personal.location.city` | `area` / `companyAreaId` | город → `area_id` (`get_area_by_id`) |
| `experience[].position` | `profile.experience[].position` | — |
| `experience[].company` | `companyId`/`employerId` + `companyName` | найти в `autosuggest/multiprefix` → взять `id`; иначе `companyName` + `companyId:null` |
| `experience[].period.start` | `profile.experience[].startDate` | `YYYY-MM` → `YYYY-MM-01` |
| `experience[].period.end` | `profile.experience[].endDate` | `present`/`null` → `null`; иначе `YYYY-MM-01` |
| `experience[].industry` | `companyIndustryId` / `companyIndustries` | из справочника отраслей (даёт `autosuggest`) |
| `experience[].projects[]` | `profile.experience[].description` | проекты/достижения/стек → свободный текст с `\n` |
| (привязка опыта к резюме) | `profile.experience[].resumes[]` | добавить `{hash: <resumeHash>}` |
| `skills.professional` | key skills (через `suggest_skills`) | — |
| `about.summary` | `skills` (partial edit `/applicant/resume/edit`) | **имя поля hh — `skills`**, массив с одной строкой |
| `desired_position.work_format` | `workFormats[]` | `удалёнка/офис/гибрид` → `REMOTE`/`ON_SITE`/`HYBRID` |
| `desired_position.employment_type` | `employmentForms[]` | `полная` → `FULL` (и т.д.) |
| `desired_position.salary` | `salary[]` | — |
| (видимость резюме) | `accessType[]` + `setkaAccess[]` | «видно всем» → `["clients"]` + `["everyone"]` |
| (фото, обязательно) | `update_resumes` → `items[].photo[]` | числовой `id` загруженного фото |
| `skills.languages[]` | (не снято отдельным сегментом) | справочник языков/уровней |
| `education[].institution` | `profile.primaryEducation[].name` | часть мастера (снято) |
| `education[].specialty` | `profile.primaryEducation[].result` | — |
| `education[].graduation_year` | `profile.primaryEducation[].year` | — |
| `education[].level` | `profile.primaryEducation[].educationLevel` | `higher`/… (справочник уровней) |

---

## Модель состояния публикации

Ответ partial-edit несёт `resume._attributes` и `resume._conditions` — фактическое состояние резюме
(проверять надо их, а не HTTP-код: ошибку валидации hh отдаёт телом при 200):

- `status` (`new` = черновик), `hasPublicVisibility` (видно ли работодателям);
- `publishState` (`ready`, когда контент валиден), `percent` (процент заполнения);
- `canPublishOrUpdate` — можно ли публиковать/обновлять сейчас; `nextPublishAt` — до этого времени
  действует **кулдаун ~4 часа** (`update_timeout: 14400000` мс) между публикациями/обновлениями;
- `_conditions.<field>.status` (`ok`/`green`/`inactive` = не блокирует) — что ещё не заполнено.

Наблюдение живой отправки: после применения блоков и `accessType=clients` все условия ok/green,
`publishState: ready`, `percent: 77`, но `status: new`, `hasPublicVisibility: false`,
`canPublishOrUpdate: false` (кулдаун). Вывод: `accessType` задаёт видимость, но **не активирует** черновик.

---

## Открытые вопросы и следующий шаг

- **Активация публикации — главный пробел.** Перевод `status: new` → опубликовано
  (`hasPublicVisibility: true`) — отдельное действие, не покрытое partial-edit `accessType`. Снять
  коротким прогоном: на резюме нажать «Опубликовать»/«Разместить» и захватить запрос (учесть кулдаун
  `canPublishOrUpdate`/`nextPublishAt`, ~4ч).
- **employmentForms** — константы частичной/проектной занятости (подтверждён живой отправкой только
  `FULL`; `PART` отклонён `No enum constant`).
- **«О себе» — закрыто.** Partial-edit, поле `skills`.
- **Образование — закрыто.** Снято в мастере: `profile.primaryEducation[]`
  (`{id, educationLevel, year, name, result, facultyId, specialtyId, universityId}`), `elementaryEducation[]`.
- **Фото — закрыто для штатного сценария.** Прикрепление существующего фото снято (`update_resumes` →
  `photo:[id]`); клиент переиспользует фиксированный `id 198671182`. Загрузка нового файла (даёт новый id) —
  отдельный флоу, для публикации не нужен.
- **Языки.** Форма сохранения не снята — добрать отдельно (низкий приоритет).
- **Связь хэшей.** Два хэша: `resumeHash` (`28078870…`) и хэш в `experience.resumes` (`8e83ae39…`).
  Уточнить, один ресурс на разных стадиях или разные id.
- **Два механизма сохранения.** Мастер создания → `resume/update` (шард `resume-profile-front`); правка
  существующего резюме → `/applicant/resume/edit` (основной сайт). Клиенту решить, что использовать: гнать
  всё через мастер `resume/update` или создавать скелет и дозаполнять partial-edit.
- **CSRF-токен и куки для чистого HTTP.** Значение `x-xsrftoken` фронт берёт из своей сессии. Развилка
  реализации клиента:
  - **чистый HTTP** (requests): нужно вытащить `x-xsrftoken` и куки из сохранённой сессии Playwright и
    повторять запросы `create`/`update` — быстро, но хрупко к антиботу и ротации токена;
  - **Playwright-driven**: выполнять те же POST из контекста браузера (`page.request`/`evaluate fetch`) под
    живой сессией — токен и куки подставляются автоматически, устойчивее к антиботу.
  **Решаем следующим проходом** по этим данным; для публикации опыта ключевой факт уже есть — это
  `profile.experience[]` + `resumes[]` внутри `resume/update`.

---

## Версионирование

| Версия | Дата | Задача | Агент | Модель | Описание изменений |
|--------|------|--------|-------|--------|--------------------|
| 1.0.0 | 2026-09-14 | Запрос пользователя: разведка API создания резюме на hh | Claude Code | Claude Opus 4.8 | Начальное создание каркаса доки: разделы авторизации и шести сегментов флоу, таблица маппинга «канон резюме → API hh», раздел открытых вопросов. Поля помечены `— (не снято)` до прохождения разведки |
| 1.1.0 | 2026-09-14 | Запрос пользователя: разведка API создания резюме на hh | Claude Code | Claude Opus 4.8 | Заполнено по итогам живой разведки (`output/hh-recon/20260914222247`): хост `resume-profile-front.hh.ru`, авторизация cookie + `x-xsrftoken`; ядро API `/profile/shards/{resume/create,resume/update,profession_suggestions,dictionaries/suggest_skills,autosuggest/multiprefix/v2,duties_suggestions,dictionaries/get_area_by_id}`. Зафиксирована модель: опыт — сущность уровня профиля (`profile.experience[]`) с привязкой к резюме через `resumes[{hash}]`, отдельного endpoint создания опыта нет — всё в `resume/update`. Разобрана «подсветка» компании (`autosuggest` → `companyId/employerId`, `companyState: APPROVED`). Заполнена таблица маппинга. Открытые вопросы: сигнал публикации, связь хэшей, образование/языки/о-себе, выбор HTTP vs Playwright для клиента |
| 1.1.1 | 2026-09-14 | Уточнение пользователя: образование заполняется в мастере, «о себе» — потом | Claude Code | Claude Opus 4.8 | Уточнено по данным того же прогона: образование снято в мастере — `profile.primaryEducation[]`/`elementaryEducation[]` (уровень профиля, сохраняется `resume/update`), из открытых вопросов убрано. Таблица маппинга образования детализирована реальными полями (`name`/`result`/`year`/`educationLevel`). Блок «О себе» подтверждён как отдельный пост-шаг (не в мастере) — остаётся приоритетным к добору вместе с сигналом публикации и языками |
| 1.2.0 | 2026-09-14 | Запрос пользователя: второй прогон — «о себе», формат работы, фото, видимость | Claude Code | Claude Opus 4.8 | Добавлен раздел «Правка существующего резюме (partial edit)» по прогону `output/hh-recon/20260914225446`: правки блоков идут через `POST /applicant/resume/edit?resume=<hash>` (основной сайт hh, не шард). Сняты формы: «О себе» → поле `skills`; формат работы/должность → `workFormats`/`employmentForms`/`travelTime`/`businessTripReadiness`/`salary`; видимость → `accessType:["clients"]`+`setkaAccess:["everyone"]` (аналог публикации — вопрос публикации закрыт); фото → `POST /profile/shards/resume/update_resumes` с `photo:[id]`. Таблица маппинга дополнена (о себе, формат работы, занятость, зарплата, видимость, фото). Хосты уточнены: шарды `resume-profile-front.hh.ru`, правка — `hh.ru`. Открыто: upload-endpoint фото, языки, связь хэшей |
| 1.2.1 | 2026-09-14 | Уточнение пользователя: фото — выбор существующего снимка, снято | Claude Code | Claude Opus 4.8 | Исправлена трактовка фото: снятый вызов `update_resumes` с `photo:[198671182]` — это и есть выбор уже загруженного в аккаунт фото (в сегменте `photo`), а не «только привязка при неснятой загрузке». Для штатной публикации загрузка нового файла не нужна: клиент переиспользует фиксированный `id 198671182`. Пункт открытых вопросов про фото понижен до «загрузка нового файла — отдельный флоу, не нужен» |
| 1.3.0 | 2026-09-15 | Живая проверка клиента публикации: реальный apply+publish | Claude Code | Claude Opus 4.8 | По итогам живой отправки на резюме `28078870`: добавлен раздел «Модель состояния публикации» (`resume._attributes`/`_conditions`: `status`/`publishState`/`percent`/`canPublishOrUpdate`/`hasPublicVisibility`/`nextPublishAt`, кулдаун ~4ч). Исправлены две трактовки: (1) `professionalRole` id лежит в `items[].professionalRoles[].id` (96), а не в `items[].id` (46, id подсказки); (2) выставление `accessType` — это настройка видимости, а НЕ активация: на черновике `status: new` резюме публичным не становится (`hasPublicVisibility: false`), активация публикации не снята и стала главным открытым вопросом. `employmentForms`: подтверждён только `FULL`, `PART` отклонён (`No enum constant`). Добавлены enum `accessType`/`setkaAccess`. Проверять статус надо телом ответа, а не HTTP-кодом (hh отдаёт `@code=400` при 200) |

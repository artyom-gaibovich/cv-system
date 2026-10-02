-- =============================================================================
-- schema.sql — единственный источник истины о структуре БД cv-system (PostgreSQL)
-- =============================================================================
--
-- Назначение: реляционная модель двух доменов проекта.
--   * rules.*  — реестр правил резюме (категории, правила, паки ролей, история версий).
--   * resume.* — канонические резюме (кандидаты, версии, опыт, проекты, навыки).
--
-- Источники истины на момент создания модели:
--   * правила  — rules/categories/*.json  (10 категорий, 104 правила)
--   * роли     — rules/roles/<role>/<pack>.json (5 паков)
--   * резюме   — output/resumes/Version<ts>_resume_<slug>[_<variant>].json
--
-- Принципы модели:
--   * Полная нормализация: вложенные структуры JSON разложены в дочерние таблицы
--     с сохранением порядка (колонка position/ord). JSONB не используется.
--   * Версионность: история изменений правил/паков — в rules.changelog; версионность
--     резюме встроена (каждая строка resume.resume — отдельная версия кандидата).
--
-- ВАЖНО: файл описывает целевую структуру. БД здесь не создаётся и миграции не
--        запускаются — этим займутся отдельные миграции позже.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS rules;
CREATE SCHEMA IF NOT EXISTS resume;

-- =============================================================================
-- Домен rules: перечислимые типы
-- =============================================================================

-- Шкала критичности правила.
CREATE TYPE rules.severity AS ENUM ('blocker', 'weak', 'soft');

-- Способ проверки правила.
CREATE TYPE rules.check_method AS ENUM ('deterministic', 'llm', 'mixed', 'human');

-- Назначение категории правил.
CREATE TYPE rules.category_kind AS ENUM (
    'validation',   -- валидация
    'generation',   -- генерация/чистка
    'selection',    -- отбор
    'collection',   -- сбор (интейк)
    'analysis',     -- анализ (разбор отказа)
    'adaptation',   -- адаптация под площадку
    'action'        -- действие (публикация)
);

-- Тип сущности, за которой закреплена запись истории версий.
CREATE TYPE rules.changelog_entity AS ENUM ('category', 'rule', 'role_pack');

-- =============================================================================
-- Домен rules: категории и правила
-- =============================================================================

-- Категория правил (STRUCT, KW, CR, FX, EV, IN, PLAT, CL, HHP, RJ).
CREATE TABLE rules.category (
    id            TEXT PRIMARY KEY,                 -- канонический код: 'CR', 'HHP', ...
    name          TEXT NOT NULL,
    purpose       TEXT NOT NULL,
    kind          rules.category_kind NOT NULL,
    role_agnostic BOOLEAN NOT NULL DEFAULT TRUE,
    provenance    TEXT
);

-- Шкала критичности, объявленная категорией (category.severity_scale в JSON).
CREATE TABLE rules.category_severity (
    category_id TEXT NOT NULL REFERENCES rules.category (id) ON DELETE CASCADE,
    level       rules.severity NOT NULL,
    position    INT NOT NULL,
    PRIMARY KEY (category_id, level)
);

-- Правило категории (CR-006, HHP-013, ...).
CREATE TABLE rules.rule (
    id           TEXT PRIMARY KEY,                  -- '{CODE}-NNN'
    category_id  TEXT NOT NULL REFERENCES rules.category (id) ON DELETE CASCADE,
    severity     rules.severity NOT NULL,
    check_method rules.check_method NOT NULL,
    statement    TEXT NOT NULL,
    rationale    TEXT,
    detector     TEXT,                              -- имя детектора в движке (для deterministic/mixed)
    example_bad  TEXT,
    example_good TEXT,
    ord          INT NOT NULL                       -- порядок внутри категории
);

CREATE INDEX idx_rule_category ON rules.rule (category_id);

-- applies_to.roles: к каким ролям применимо правило ('*' — все).
CREATE TABLE rules.rule_applies_role (
    rule_id  TEXT NOT NULL REFERENCES rules.rule (id) ON DELETE CASCADE,
    role     TEXT NOT NULL,
    position INT NOT NULL,
    PRIMARY KEY (rule_id, role)
);

-- applies_to.seniority: к каким грейдам применимо правило ('*' — все).
CREATE TABLE rules.rule_applies_seniority (
    rule_id   TEXT NOT NULL REFERENCES rules.rule (id) ON DELETE CASCADE,
    seniority TEXT NOT NULL,
    position  INT NOT NULL,
    PRIMARY KEY (rule_id, seniority)
);

-- applies_to.sections: к каким секциям резюме применимо правило.
CREATE TABLE rules.rule_applies_section (
    rule_id  TEXT NOT NULL REFERENCES rules.rule (id) ON DELETE CASCADE,
    section  TEXT NOT NULL,
    position INT NOT NULL,
    PRIMARY KEY (rule_id, section)
);

-- applies_to.platforms: к каким площадкам применимо правило ('hh', ...).
CREATE TABLE rules.rule_applies_platform (
    rule_id  TEXT NOT NULL REFERENCES rules.rule (id) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    position INT NOT NULL,
    PRIMARY KEY (rule_id, platform)
);

-- =============================================================================
-- Домен rules: роли и паки ролей
-- =============================================================================

-- Каноническая роль (go_developer, data_engineer, system_analyst, _general).
CREATE TABLE rules.role (
    id   TEXT PRIMARY KEY,                          -- 'go_developer', '_general', ...
    name TEXT NOT NULL
);

-- Пак роли по грейду (go_developer/middle, go_developer/senior, <role>/profile).
CREATE TABLE rules.role_pack (
    id          BIGSERIAL PRIMARY KEY,
    role_id     TEXT NOT NULL REFERENCES rules.role (id) ON DELETE CASCADE,
    pack_key    TEXT NOT NULL,                      -- stem файла: 'middle' | 'senior' | 'profile'
    name        TEXT NOT NULL,                      -- role.name внутри пака
    seniority   TEXT NOT NULL,                      -- role.seniority: 'middle' | 'senior' | '*'
    experience  TEXT,                               -- role.experience, напр. '3–4 года'
    description TEXT,
    positioning TEXT,
    UNIQUE (role_id, pack_key)
);

-- plausible_stack: группы стека и их элементы (dict группа → список).
CREATE TABLE rules.role_pack_stack (
    pack_id     BIGINT NOT NULL REFERENCES rules.role_pack (id) ON DELETE CASCADE,
    stack_group TEXT NOT NULL,                      -- 'язык', 'хранилища', ...
    item        TEXT NOT NULL,
    position    INT NOT NULL,
    PRIMARY KEY (pack_id, stack_group, position)
);

-- achievement_archetypes: типовые формулировки достижений.
CREATE TABLE rules.role_pack_archetype (
    pack_id  BIGINT NOT NULL REFERENCES rules.role_pack (id) ON DELETE CASCADE,
    text     TEXT NOT NULL,
    position INT NOT NULL,
    PRIMARY KEY (pack_id, position)
);

-- role_specifics: специфика роли.
CREATE TABLE rules.role_pack_specific (
    pack_id  BIGINT NOT NULL REFERENCES rules.role_pack (id) ON DELETE CASCADE,
    text     TEXT NOT NULL,
    position INT NOT NULL,
    PRIMARY KEY (pack_id, position)
);

-- red_flags: красные флаги роли.
CREATE TABLE rules.role_pack_red_flag (
    pack_id  BIGINT NOT NULL REFERENCES rules.role_pack (id) ON DELETE CASCADE,
    text     TEXT NOT NULL,
    position INT NOT NULL,
    PRIMARY KEY (pack_id, position)
);

-- about_examples: примеры блока «о себе» (пара bad/good).
CREATE TABLE rules.role_pack_about_example (
    pack_id  BIGINT NOT NULL REFERENCES rules.role_pack (id) ON DELETE CASCADE,
    bad      TEXT,
    good     TEXT,
    position INT NOT NULL,
    PRIMARY KEY (pack_id, position)
);

-- =============================================================================
-- Домен rules: история версий (version[] из JSON-файлов + версионность правил)
-- =============================================================================

-- Единая история изменений домена правил. Запись version[] каждого файла
-- категории/пака ложится сюда; та же таблица адресует версии отдельных правил
-- (entity_type='rule', entity_key='CR-006').
CREATE TABLE rules.changelog (
    id          BIGSERIAL PRIMARY KEY,
    entity_type rules.changelog_entity NOT NULL,
    entity_key  TEXT NOT NULL,                      -- 'CR' | 'go_developer/middle' | 'CR-006'
    version     TEXT NOT NULL,
    released_on DATE,
    task        TEXT,
    agent       TEXT,
    model       TEXT,
    changes     TEXT,
    seq         INT NOT NULL,                       -- порядок записи в истории сущности
    UNIQUE (entity_type, entity_key, version)
);

-- =============================================================================
-- Домен resume: кандидат и версия резюме
-- =============================================================================

-- Кандидат — устойчивая идентичность; снимок персональных данных живёт в версии.
CREATE TABLE resume.candidate (
    slug      TEXT PRIMARY KEY,                     -- meta.candidate_slug
    full_name TEXT NOT NULL
);

-- Версия резюме. Каждая строка — отдельная версия кандидата (встроенная версионность).
CREATE TABLE resume.resume (
    id             BIGSERIAL PRIMARY KEY,
    candidate_slug TEXT NOT NULL REFERENCES resume.candidate (slug) ON DELETE CASCADE,
    version_label  TEXT NOT NULL,                   -- 'Version20260912121500'
    variant        TEXT,                            -- суффикс файла: 'base' | 'sysanal' | 'nodejs' | ...
    -- meta
    schema_version TEXT,
    source_format  TEXT,
    parsed_at      TIMESTAMPTZ,
    target_role    TEXT,
    -- personal (снимок на момент версии)
    full_name      TEXT NOT NULL,
    gender         TEXT,
    age            INT,
    birth_date     DATE,
    phone          TEXT,
    email          TEXT,
    telegram       TEXT,
    city           TEXT,
    metro          TEXT,
    citizenship    TEXT,
    work_permit    TEXT,
    relocation     TEXT,
    business_trips TEXT,
    -- desired_position
    desired_title        TEXT,
    desired_work_format  TEXT,
    desired_commute_time TEXT,
    -- about
    about_summary        TEXT,
    about_motivation     TEXT,
    about_extra_contacts TEXT,
    UNIQUE (candidate_slug, version_label, variant)
);

CREATE INDEX idx_resume_candidate ON resume.resume (candidate_slug);

-- personal.contacts.other: дополнительные контакты.
CREATE TABLE resume.contact_other (
    resume_id BIGINT NOT NULL REFERENCES resume.resume (id) ON DELETE CASCADE,
    value     TEXT NOT NULL,
    position  INT NOT NULL,
    PRIMARY KEY (resume_id, position)
);

-- desired_position.specializations.
CREATE TABLE resume.resume_specialization (
    resume_id BIGINT NOT NULL REFERENCES resume.resume (id) ON DELETE CASCADE,
    value     TEXT NOT NULL,
    position  INT NOT NULL,
    PRIMARY KEY (resume_id, position)
);

-- desired_position.employment_type.
CREATE TABLE resume.resume_employment_type (
    resume_id BIGINT NOT NULL REFERENCES resume.resume (id) ON DELETE CASCADE,
    value     TEXT NOT NULL,
    position  INT NOT NULL,
    PRIMARY KEY (resume_id, position)
);

-- =============================================================================
-- Домен resume: опыт → проекты → достижения / технологии
-- =============================================================================

-- experience[]: место работы.
CREATE TABLE resume.experience (
    id              BIGSERIAL PRIMARY KEY,
    resume_id       BIGINT NOT NULL REFERENCES resume.resume (id) ON DELETE CASCADE,
    company         TEXT NOT NULL,
    industry        TEXT,
    period_start    TEXT,                           -- 'YYYY-MM'
    period_end      TEXT,                           -- 'YYYY-MM' | 'present'
    duration_months INT,
    position        TEXT,
    ord             INT NOT NULL                    -- порядок мест работы
);

CREATE INDEX idx_experience_resume ON resume.experience (resume_id);

-- experience[].projects[]: проект в рамках места работы.
CREATE TABLE resume.project (
    id            BIGSERIAL PRIMARY KEY,
    experience_id BIGINT NOT NULL REFERENCES resume.experience (id) ON DELETE CASCADE,
    name          TEXT,                             -- может быть null (NDA)
    description   TEXT,
    contractor    TEXT,
    ord           INT NOT NULL
);

CREATE INDEX idx_project_experience ON resume.project (experience_id);

-- projects[].achievements[].
CREATE TABLE resume.project_achievement (
    project_id BIGINT NOT NULL REFERENCES resume.project (id) ON DELETE CASCADE,
    text       TEXT NOT NULL,
    position   INT NOT NULL,
    PRIMARY KEY (project_id, position)
);

-- projects[].technologies[].
CREATE TABLE resume.project_technology (
    project_id BIGINT NOT NULL REFERENCES resume.project (id) ON DELETE CASCADE,
    technology TEXT NOT NULL,
    position   INT NOT NULL,
    PRIMARY KEY (project_id, position)
);

-- =============================================================================
-- Домен resume: образование и навыки
-- =============================================================================

-- education[].
CREATE TABLE resume.education (
    id              BIGSERIAL PRIMARY KEY,
    resume_id       BIGINT NOT NULL REFERENCES resume.resume (id) ON DELETE CASCADE,
    level           TEXT,
    institution     TEXT NOT NULL,
    graduation_year INT,
    specialty       TEXT,
    ord             INT NOT NULL
);

CREATE INDEX idx_education_resume ON resume.education (resume_id);

-- skills.languages[].
CREATE TABLE resume.language (
    resume_id BIGINT NOT NULL REFERENCES resume.resume (id) ON DELETE CASCADE,
    language  TEXT NOT NULL,
    level     TEXT,
    position  INT NOT NULL,
    PRIMARY KEY (resume_id, position)
);

-- skills.professional[].
CREATE TABLE resume.skill (
    resume_id BIGINT NOT NULL REFERENCES resume.resume (id) ON DELETE CASCADE,
    skill     TEXT NOT NULL,
    position  INT NOT NULL,
    PRIMARY KEY (resume_id, position)
);

-- =============================================================================
-- Комментарии: перечислимые типы
-- =============================================================================

COMMENT ON TYPE rules.severity IS 'Шкала критичности правила: blocker — жёсткий стоп, weak — важное, soft — рекомендация';
COMMENT ON TYPE rules.check_method IS 'Способ проверки правила: deterministic (движок), llm (семантика), mixed, human (ревьюер)';
COMMENT ON TYPE rules.category_kind IS 'Назначение категории: validation, generation, selection, collection, analysis, adaptation, action';
COMMENT ON TYPE rules.changelog_entity IS 'Тип сущности, за которой закреплена запись истории версий: category, rule, role_pack';

-- =============================================================================
-- Комментарии: домен rules
-- =============================================================================

COMMENT ON TABLE  rules.category IS 'Категория правил резюме (STRUCT, KW, CR, FX, EV, IN, PLAT, CL, HHP, RJ)';
COMMENT ON COLUMN rules.category.id IS 'Канонический код категории: CR, HHP, ...';
COMMENT ON COLUMN rules.category.name IS 'Человекочитаемое имя категории';
COMMENT ON COLUMN rules.category.purpose IS 'Назначение категории: что она регулирует';
COMMENT ON COLUMN rules.category.kind IS 'Тип назначения категории (валидация/генерация/отбор/...)';
COMMENT ON COLUMN rules.category.role_agnostic IS 'Ролеагностична ли категория (специфика ролей вынесена в паки)';
COMMENT ON COLUMN rules.category.provenance IS 'Происхождение категории: откуда обобщены правила';

COMMENT ON TABLE  rules.category_severity IS 'Шкала критичности, объявленная категорией (severity_scale)';
COMMENT ON COLUMN rules.category_severity.category_id IS 'Ссылка на категорию';
COMMENT ON COLUMN rules.category_severity.level IS 'Уровень критичности из шкалы';
COMMENT ON COLUMN rules.category_severity.position IS 'Порядок уровня в шкале';

COMMENT ON TABLE  rules.rule IS 'Правило категории (CR-006, HHP-013, ...)';
COMMENT ON COLUMN rules.rule.id IS 'Код правила в формате {CODE}-NNN';
COMMENT ON COLUMN rules.rule.category_id IS 'Ссылка на категорию правила';
COMMENT ON COLUMN rules.rule.severity IS 'Критичность правила';
COMMENT ON COLUMN rules.rule.check_method IS 'Как правило проверяется';
COMMENT ON COLUMN rules.rule.statement IS 'Краткая суть правила (одна фраза)';
COMMENT ON COLUMN rules.rule.rationale IS 'Почему правило существует';
COMMENT ON COLUMN rules.rule.detector IS 'Имя детектора в движке (для deterministic/mixed), необязательно';
COMMENT ON COLUMN rules.rule.example_bad IS 'Пример нарушения правила (example.bad)';
COMMENT ON COLUMN rules.rule.example_good IS 'Пример корректного варианта (example.good)';
COMMENT ON COLUMN rules.rule.ord IS 'Порядок правила внутри категории';

COMMENT ON TABLE  rules.rule_applies_role IS 'applies_to.roles: к каким ролям применимо правило';
COMMENT ON COLUMN rules.rule_applies_role.rule_id IS 'Ссылка на правило';
COMMENT ON COLUMN rules.rule_applies_role.role IS 'Код роли или ''*'' — все роли';
COMMENT ON COLUMN rules.rule_applies_role.position IS 'Порядок в списке ролей';

COMMENT ON TABLE  rules.rule_applies_seniority IS 'applies_to.seniority: к каким грейдам применимо правило';
COMMENT ON COLUMN rules.rule_applies_seniority.rule_id IS 'Ссылка на правило';
COMMENT ON COLUMN rules.rule_applies_seniority.seniority IS 'Грейд или ''*'' — все грейды';
COMMENT ON COLUMN rules.rule_applies_seniority.position IS 'Порядок в списке грейдов';

COMMENT ON TABLE  rules.rule_applies_section IS 'applies_to.sections: к каким секциям резюме применимо правило';
COMMENT ON COLUMN rules.rule_applies_section.rule_id IS 'Ссылка на правило';
COMMENT ON COLUMN rules.rule_applies_section.section IS 'Код секции резюме (achievements, about, ...)';
COMMENT ON COLUMN rules.rule_applies_section.position IS 'Порядок в списке секций';

COMMENT ON TABLE  rules.rule_applies_platform IS 'applies_to.platforms: к каким площадкам применимо правило';
COMMENT ON COLUMN rules.rule_applies_platform.rule_id IS 'Ссылка на правило';
COMMENT ON COLUMN rules.rule_applies_platform.platform IS 'Код площадки (hh, ...)';
COMMENT ON COLUMN rules.rule_applies_platform.position IS 'Порядок в списке площадок';

COMMENT ON TABLE  rules.role IS 'Каноническая роль (go_developer, data_engineer, system_analyst, _general)';
COMMENT ON COLUMN rules.role.id IS 'Код роли; ''_general'' — ролеагностичный дефолт';
COMMENT ON COLUMN rules.role.name IS 'Человекочитаемое имя роли';

COMMENT ON TABLE  rules.role_pack IS 'Пак роли по грейду (go_developer/middle, <role>/profile)';
COMMENT ON COLUMN rules.role_pack.id IS 'Суррогатный идентификатор пака';
COMMENT ON COLUMN rules.role_pack.role_id IS 'Ссылка на роль';
COMMENT ON COLUMN rules.role_pack.pack_key IS 'Ключ пака = stem файла: middle | senior | profile';
COMMENT ON COLUMN rules.role_pack.name IS 'Имя роли внутри пака (role.name)';
COMMENT ON COLUMN rules.role_pack.seniority IS 'Грейд пака: middle | senior | ''*''';
COMMENT ON COLUMN rules.role_pack.experience IS 'Ориентир по опыту, напр. ''3–4 года''';
COMMENT ON COLUMN rules.role_pack.description IS 'Короткое описание позиционирования пака';
COMMENT ON COLUMN rules.role_pack.positioning IS 'Развёрнутое позиционирование роли/грейда';

COMMENT ON TABLE  rules.role_pack_stack IS 'plausible_stack: правдоподобный стек пака по группам';
COMMENT ON COLUMN rules.role_pack_stack.pack_id IS 'Ссылка на пак роли';
COMMENT ON COLUMN rules.role_pack_stack.stack_group IS 'Группа стека (язык, хранилища, очереди, ...)';
COMMENT ON COLUMN rules.role_pack_stack.item IS 'Элемент стека внутри группы';
COMMENT ON COLUMN rules.role_pack_stack.position IS 'Порядок элемента внутри группы';

COMMENT ON TABLE  rules.role_pack_archetype IS 'achievement_archetypes: типовые формулировки достижений';
COMMENT ON COLUMN rules.role_pack_archetype.pack_id IS 'Ссылка на пак роли';
COMMENT ON COLUMN rules.role_pack_archetype.text IS 'Текст архетипа достижения';
COMMENT ON COLUMN rules.role_pack_archetype.position IS 'Порядок архетипа';

COMMENT ON TABLE  rules.role_pack_specific IS 'role_specifics: специфика роли';
COMMENT ON COLUMN rules.role_pack_specific.pack_id IS 'Ссылка на пак роли';
COMMENT ON COLUMN rules.role_pack_specific.text IS 'Текст пункта специфики роли';
COMMENT ON COLUMN rules.role_pack_specific.position IS 'Порядок пункта';

COMMENT ON TABLE  rules.role_pack_red_flag IS 'red_flags: красные флаги роли';
COMMENT ON COLUMN rules.role_pack_red_flag.pack_id IS 'Ссылка на пак роли';
COMMENT ON COLUMN rules.role_pack_red_flag.text IS 'Текст красного флага';
COMMENT ON COLUMN rules.role_pack_red_flag.position IS 'Порядок флага';

COMMENT ON TABLE  rules.role_pack_about_example IS 'about_examples: примеры блока «о себе» (пара bad/good)';
COMMENT ON COLUMN rules.role_pack_about_example.pack_id IS 'Ссылка на пак роли';
COMMENT ON COLUMN rules.role_pack_about_example.bad IS 'Плохой пример формулировки «о себе»';
COMMENT ON COLUMN rules.role_pack_about_example.good IS 'Хороший пример формулировки «о себе»';
COMMENT ON COLUMN rules.role_pack_about_example.position IS 'Порядок примера';

COMMENT ON TABLE  rules.changelog IS 'История версий домена правил (version[] файлов + версии правил)';
COMMENT ON COLUMN rules.changelog.id IS 'Суррогатный идентификатор записи истории';
COMMENT ON COLUMN rules.changelog.entity_type IS 'Тип версионируемой сущности';
COMMENT ON COLUMN rules.changelog.entity_key IS 'Ключ сущности: CR | go_developer/middle | CR-006';
COMMENT ON COLUMN rules.changelog.version IS 'Версия (SemVer-подобная строка)';
COMMENT ON COLUMN rules.changelog.released_on IS 'Дата изменения';
COMMENT ON COLUMN rules.changelog.task IS 'Источник изменения: задача/тикет/запрос';
COMMENT ON COLUMN rules.changelog.agent IS 'LLM-агент или инструмент, внёсший изменение';
COMMENT ON COLUMN rules.changelog.model IS 'Модель LLM, использованная при изменении';
COMMENT ON COLUMN rules.changelog.changes IS 'Описание изменения';
COMMENT ON COLUMN rules.changelog.seq IS 'Порядок записи в истории сущности';

-- =============================================================================
-- Комментарии: домен resume
-- =============================================================================

COMMENT ON TABLE  resume.candidate IS 'Кандидат — устойчивая идентичность; снимок персональных данных живёт в версии';
COMMENT ON COLUMN resume.candidate.slug IS 'Слаг кандидата (meta.candidate_slug)';
COMMENT ON COLUMN resume.candidate.full_name IS 'Каноническое ФИО кандидата';

COMMENT ON TABLE  resume.resume IS 'Версия резюме: каждая строка — отдельная версия кандидата';
COMMENT ON COLUMN resume.resume.id IS 'Суррогатный идентификатор версии резюме';
COMMENT ON COLUMN resume.resume.candidate_slug IS 'Ссылка на кандидата';
COMMENT ON COLUMN resume.resume.version_label IS 'Метка версии: Version<timestamp>';
COMMENT ON COLUMN resume.resume.variant IS 'Суффикс варианта файла: base | sysanal | nodejs | ...';
COMMENT ON COLUMN resume.resume.schema_version IS 'Версия канонической схемы резюме (meta.schema_version)';
COMMENT ON COLUMN resume.resume.source_format IS 'Исходный формат резюме (txt, pdf, ...)';
COMMENT ON COLUMN resume.resume.parsed_at IS 'Момент разбора резюме (meta.parsed_at)';
COMMENT ON COLUMN resume.resume.target_role IS 'Целевая роль версии (meta.target_role)';
COMMENT ON COLUMN resume.resume.full_name IS 'ФИО на момент версии (снимок personal.full_name)';
COMMENT ON COLUMN resume.resume.gender IS 'Пол (personal.gender)';
COMMENT ON COLUMN resume.resume.age IS 'Возраст (personal.age)';
COMMENT ON COLUMN resume.resume.birth_date IS 'Дата рождения (personal.birth_date)';
COMMENT ON COLUMN resume.resume.phone IS 'Телефон (contacts.phone)';
COMMENT ON COLUMN resume.resume.email IS 'E-mail (contacts.email)';
COMMENT ON COLUMN resume.resume.telegram IS 'Telegram (contacts.telegram)';
COMMENT ON COLUMN resume.resume.city IS 'Город проживания (location.city)';
COMMENT ON COLUMN resume.resume.metro IS 'Станция метро (location.metro)';
COMMENT ON COLUMN resume.resume.citizenship IS 'Гражданство (personal.citizenship)';
COMMENT ON COLUMN resume.resume.work_permit IS 'Разрешение на работу (personal.work_permit)';
COMMENT ON COLUMN resume.resume.relocation IS 'Готовность к переезду (personal.relocation)';
COMMENT ON COLUMN resume.resume.business_trips IS 'Готовность к командировкам (personal.business_trips)';
COMMENT ON COLUMN resume.resume.desired_title IS 'Желаемая должность (desired_position.title)';
COMMENT ON COLUMN resume.resume.desired_work_format IS 'Желаемый формат работы (desired_position.work_format)';
COMMENT ON COLUMN resume.resume.desired_commute_time IS 'Приемлемое время в пути (desired_position.commute_time)';
COMMENT ON COLUMN resume.resume.about_summary IS 'Блок «о себе»: краткое саммари (about.summary)';
COMMENT ON COLUMN resume.resume.about_motivation IS 'Блок «о себе»: мотивация (about.motivation)';
COMMENT ON COLUMN resume.resume.about_extra_contacts IS 'Дополнительные контакты (about.extra_contacts)';

COMMENT ON TABLE  resume.contact_other IS 'personal.contacts.other: дополнительные контакты';
COMMENT ON COLUMN resume.contact_other.resume_id IS 'Ссылка на версию резюме';
COMMENT ON COLUMN resume.contact_other.value IS 'Значение контакта';
COMMENT ON COLUMN resume.contact_other.position IS 'Порядок контакта';

COMMENT ON TABLE  resume.resume_specialization IS 'desired_position.specializations: специализации';
COMMENT ON COLUMN resume.resume_specialization.resume_id IS 'Ссылка на версию резюме';
COMMENT ON COLUMN resume.resume_specialization.value IS 'Специализация';
COMMENT ON COLUMN resume.resume_specialization.position IS 'Порядок специализации';

COMMENT ON TABLE  resume.resume_employment_type IS 'desired_position.employment_type: типы занятости';
COMMENT ON COLUMN resume.resume_employment_type.resume_id IS 'Ссылка на версию резюме';
COMMENT ON COLUMN resume.resume_employment_type.value IS 'Тип занятости';
COMMENT ON COLUMN resume.resume_employment_type.position IS 'Порядок типа занятости';

COMMENT ON TABLE  resume.experience IS 'experience[]: место работы';
COMMENT ON COLUMN resume.experience.id IS 'Суррогатный идентификатор места работы';
COMMENT ON COLUMN resume.experience.resume_id IS 'Ссылка на версию резюме';
COMMENT ON COLUMN resume.experience.company IS 'Название компании';
COMMENT ON COLUMN resume.experience.industry IS 'Сфера компании';
COMMENT ON COLUMN resume.experience.period_start IS 'Начало периода, YYYY-MM';
COMMENT ON COLUMN resume.experience.period_end IS 'Конец периода: YYYY-MM или ''present''';
COMMENT ON COLUMN resume.experience.duration_months IS 'Длительность в месяцах';
COMMENT ON COLUMN resume.experience.position IS 'Должность на месте работы';
COMMENT ON COLUMN resume.experience.ord IS 'Порядок мест работы';

COMMENT ON TABLE  resume.project IS 'experience[].projects[]: проект в рамках места работы';
COMMENT ON COLUMN resume.project.id IS 'Суррогатный идентификатор проекта';
COMMENT ON COLUMN resume.project.experience_id IS 'Ссылка на место работы';
COMMENT ON COLUMN resume.project.name IS 'Название проекта (может быть NULL при NDA)';
COMMENT ON COLUMN resume.project.description IS 'Описание проекта и роли';
COMMENT ON COLUMN resume.project.contractor IS 'Подрядчик (необязательно)';
COMMENT ON COLUMN resume.project.ord IS 'Порядок проектов внутри места работы';

COMMENT ON TABLE  resume.project_achievement IS 'projects[].achievements[]: ключевые достижения';
COMMENT ON COLUMN resume.project_achievement.project_id IS 'Ссылка на проект';
COMMENT ON COLUMN resume.project_achievement.text IS 'Текст достижения';
COMMENT ON COLUMN resume.project_achievement.position IS 'Порядок достижения';

COMMENT ON TABLE  resume.project_technology IS 'projects[].technologies[]: технологии проекта';
COMMENT ON COLUMN resume.project_technology.project_id IS 'Ссылка на проект';
COMMENT ON COLUMN resume.project_technology.technology IS 'Технология/инструмент';
COMMENT ON COLUMN resume.project_technology.position IS 'Порядок технологии';

COMMENT ON TABLE  resume.education IS 'education[]: образование';
COMMENT ON COLUMN resume.education.id IS 'Суррогатный идентификатор записи образования';
COMMENT ON COLUMN resume.education.resume_id IS 'Ссылка на версию резюме';
COMMENT ON COLUMN resume.education.level IS 'Уровень образования';
COMMENT ON COLUMN resume.education.institution IS 'Учебное заведение';
COMMENT ON COLUMN resume.education.graduation_year IS 'Год окончания';
COMMENT ON COLUMN resume.education.specialty IS 'Специальность';
COMMENT ON COLUMN resume.education.ord IS 'Порядок записей образования';

COMMENT ON TABLE  resume.language IS 'skills.languages[]: знание языков';
COMMENT ON COLUMN resume.language.resume_id IS 'Ссылка на версию резюме';
COMMENT ON COLUMN resume.language.language IS 'Язык';
COMMENT ON COLUMN resume.language.level IS 'Уровень владения языком';
COMMENT ON COLUMN resume.language.position IS 'Порядок языка';

COMMENT ON TABLE  resume.skill IS 'skills.professional[]: профессиональные навыки';
COMMENT ON COLUMN resume.skill.resume_id IS 'Ссылка на версию резюме';
COMMENT ON COLUMN resume.skill.skill IS 'Профессиональный навык';
COMMENT ON COLUMN resume.skill.position IS 'Порядок навыка';

-- =============================================================================
-- ## Changelog
-- =============================================================================

-- 2026-10-02 | Artyom Gaibovich | initial relational model: schemas rules.* (category, rule, applies_to, role, role_pack with children, changelog) and resume.* (candidate, resume version snapshot, experience, project, achievement, technology, education, language, skill)
-- 2026-10-02 | Artyom Gaibovich | added COMMENT ON for all types, tables and columns in rules.* and resume.*

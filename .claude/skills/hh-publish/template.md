# Публикация на hh — {{candidate_name}}

Резюме `{{resume_version}}` → hh резюме {{resume_hash}} ({{mode}}).

---

## Метаданные

| Поле | Значение |
|------|----------|
| Кандидат | {{candidate_name}} |
| Версия резюме | {{resume_version}} |
| Hash резюме hh | {{resume_hash}} |
| Режим | {{mode}} |
| Политика достоверности | {{fidelity}} |
| Профессиональная роль (id) | {{professional_role}} |
| Фото (id) | {{photo_id}} |
| Видимость работодателям | {{visibility}} |

---

## Блоки к отправке

| Блок | Поле hh | Значение (кратко) | Статус |
|------|---------|-------------------|--------|
| О себе | `skills` | {{about_short}} | {{about_status}} |
| Формат работы | `workFormats` | {{work_formats}} | {{jobinfo_status}} |
| Занятость | `employmentForms` | {{employment_forms}} | {{jobinfo_status}} |
| Фото | `update_resumes.photo` | {{photo_id}} | {{photo_status}} |
| Видимость | `accessType`/`setkaAccess` | {{visibility}} | {{visibility_status}} |

---

## Опыт (привязка)

| Компания | companyId | Привязан к резюме | Даты |
|----------|-----------|-------------------|------|
| {{exp_company}} | {{exp_company_id}} | {{exp_linked}} | {{exp_dates}} |

---

## Достоверность

{{fidelity_note}}

---

## Применённые правила

{{rules_note}}

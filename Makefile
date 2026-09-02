# Цели сборки и проверки резюме.
# Движок — чистый Python 3 без внешних зависимостей (tools/resume/).
#
# Примеры:
#   make resume-md       JSON=output/resumes/Version20260902125857_resume_ivan-petrov.json
#   make resume-validate JSON=output/resumes/Version20260902125857_resume_ivan-petrov.json
#   make resume          JSON=output/resumes/Version20260902125857_resume_ivan-petrov.json

PYTHON ?= python3
RESUME_DIR := tools/resume

.PHONY: resume resume-md resume-validate

## resume-md: собрать Markdown из резюме-JSON (путь в JSON=...)
resume-md:
	@test -n "$(JSON)" || { echo "Укажите путь: make resume-md JSON=<файл.json>"; exit 2; }
	@$(PYTHON) $(RESUME_DIR)/render_md.py "$(JSON)"

## resume-validate: структурная проверка резюме-JSON (путь в JSON=...)
resume-validate:
	@test -n "$(JSON)" || { echo "Укажите путь: make resume-validate JSON=<файл.json>"; exit 2; }
	@$(PYTHON) $(RESUME_DIR)/validate.py "$(JSON)"

## resume: валидация + сборка Markdown (путь в JSON=...)
resume: resume-validate resume-md

# Цели сборки и проверки резюме.
# Движок — чистый Python 3 без внешних зависимостей (tools/resume/).
#
# Примеры:
#   make resume-md       JSON=output/resumes/Version20260902125857_resume_ivan-petrov.json
#   make resume-validate JSON=output/resumes/Version20260902125857_resume_ivan-petrov.json
#   make resume          JSON=output/resumes/Version20260902125857_resume_ivan-petrov.json

PYTHON ?= python3
RESUME_DIR := tools/resume
ADAPT_DIR := tools/adapt
MD_DIR := output/md

# Параметры нишевой адаптации (make adapt-plan)
PROFILE ?= balance
CAP ?= 30

.PHONY: resume resume-md resume-validate adapt-plan

## resume-md: собрать Markdown из резюме-JSON в output/md/ (путь в JSON=...)
resume-md:
	@test -n "$(JSON)" || { echo "Укажите путь: make resume-md JSON=<файл.json>"; exit 2; }
	@mkdir -p $(MD_DIR)
	@$(PYTHON) $(RESUME_DIR)/render_md.py "$(JSON)" -o "$(MD_DIR)/$$(basename "$(JSON)" .json).md"

## resume-validate: структурная проверка резюме-JSON (путь в JSON=...)
resume-validate:
	@test -n "$(JSON)" || { echo "Укажите путь: make resume-validate JSON=<файл.json>"; exit 2; }
	@$(PYTHON) $(RESUME_DIR)/validate.py "$(JSON)"

## resume: валидация + сборка Markdown (путь в JSON=...)
resume: resume-validate resume-md

## adapt-plan: план нишевой адаптации (RESUME=<json> ARTIFACTS=<dir> PREFIX=<ts_slug> [PROFILE=] [CAP=])
adapt-plan:
	@test -n "$(RESUME)" || { echo "Укажите RESUME=<файл.json>"; exit 2; }
	@test -n "$(ARTIFACTS)" || { echo "Укажите ARTIFACTS=<каталог артефактов Prospector>"; exit 2; }
	@test -n "$(PREFIX)" || { echo "Укажите PREFIX=<префикс комплекта, напр. 20260829181056_golang>"; exit 2; }
	@$(PYTHON) $(ADAPT_DIR)/plan.py --resume "$(RESUME)" \
		--artifacts-dir "$(ARTIFACTS)" --prefix "$(PREFIX)" \
		--profile "$(PROFILE)" --cap "$(CAP)"

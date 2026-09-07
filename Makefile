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
DIFF_DIR := tools/diff
REVIEW_DIR := tools/review
RULES_DIR := rules
MD_DIR := output/md
DIFF_OUT_DIR := output/diff
REVIEW_MD_DIR := output/review

# Параметры адаптации (make adapt-plan / adapt-plan-point)
PROFILE ?= balance
CAP ?= 30
# Политика достоверности точечного режима (make adapt-plan-point)
FIDELITY ?= honest

.PHONY: resume resume-md resume-validate adapt-plan adapt-plan-point adapt-diff adapt-diff-md review review-md rules-md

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

## adapt-plan-point: план точечной адаптации под одну вакансию (RESUME=<json> VACANCY=<csv> [PROFILE=] [FIDELITY=] [CAP=])
adapt-plan-point:
	@test -n "$(RESUME)" || { echo "Укажите RESUME=<файл.json>"; exit 2; }
	@test -n "$(VACANCY)" || { echo "Укажите VACANCY=<csv одной вакансии Prospector>"; exit 2; }
	@$(PYTHON) $(ADAPT_DIR)/plan_point.py --resume "$(RESUME)" \
		--vacancy-csv "$(VACANCY)" \
		--profile "$(PROFILE)" --fidelity "$(FIDELITY)" --cap "$(CAP)"

## adapt-diff: diff-отчёт адаптации «было → стало» (BASE=<json> ADAPTED=<json> [PLAN=<json>])
adapt-diff:
	@test -n "$(BASE)" || { echo "Укажите BASE=<базовое резюме.json>"; exit 2; }
	@test -n "$(ADAPTED)" || { echo "Укажите ADAPTED=<адаптированное резюме.json>"; exit 2; }
	@$(PYTHON) $(DIFF_DIR)/diff.py --base "$(BASE)" --adapted "$(ADAPTED)" \
		$(if $(PLAN),--plan "$(PLAN)",)

## adapt-diff-md: компиляция diff-отчёта адаптации в Markdown (путь в REPORT=...)
adapt-diff-md:
	@test -n "$(REPORT)" || { echo "Укажите путь: make adapt-diff-md REPORT=<отчёт.json>"; exit 2; }
	@mkdir -p $(DIFF_OUT_DIR)
	@$(PYTHON) $(DIFF_DIR)/render_md.py "$(REPORT)" -o "$(DIFF_OUT_DIR)/$$(basename "$(REPORT)" .json).md"

## review: валидация резюме — JSON-отчёт глубины и гейт адаптации (путь в JSON=...)
review:
	@test -n "$(JSON)" || { echo "Укажите путь: make review JSON=<файл.json>"; exit 2; }
	@$(PYTHON) $(REVIEW_DIR)/report.py "$(JSON)"

## review-md: компиляция отчёта валидации в Markdown (путь в REPORT=...)
review-md:
	@test -n "$(REPORT)" || { echo "Укажите путь: make review-md REPORT=<отчёт.json>"; exit 2; }
	@mkdir -p $(REVIEW_MD_DIR)
	@$(PYTHON) $(REVIEW_DIR)/render_md.py "$(REPORT)" -o "$(REVIEW_MD_DIR)/$$(basename "$(REPORT)" .json).md"

## rules-md: компиляция JSON-реестра правил в Markdown (docs/rules/)
rules-md:
	@$(PYTHON) $(RULES_DIR)/compile.py

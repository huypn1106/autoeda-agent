PYTHON ?= .venv/bin/python
SCALE ?= small

.PHONY: up up-obs down seed demo test eval codegen

up:
	docker compose up -d postgres redis doris-fe doris-be litellm
	@echo "Waiting for Doris FE before applying init_doris.sql..."
	$(PYTHON) scripts/bootstrap_doris.py

up-obs:
	docker compose --profile observability up -d

down:
	docker compose --profile observability down

codegen:
	$(PYTHON) scripts/codegen_models.py

seed:
	$(PYTHON) -m datagen.generate --scale $(SCALE)
	$(PYTHON) -m datagen.load --scale $(SCALE)

demo:
	$(PYTHON) -m agent.demo --scale $(SCALE)

test:
	$(PYTHON) -m pytest

eval:
	$(PYTHON) -m eval.runner --scale $(SCALE)

SHELL := /bin/bash
.DEFAULT_GOAL := help

VERSION := 0.1.0
PACKAGE := lambwright

.PHONY: help list clean dist compile release docs \
	napoleon-gate napoleon-gate-strict napoleon-gate-baseline \
	graphify-bare graphify


help: ## Show make targets and docs.
	@awk 'BEGIN {FS = ":.*## "; printf "\nTargets:\n\n"} /^[a-zA-Z0-9_.-]+:.*## / {printf "  %-28s %s\n", $$1, $$2} END {print ""}' $(MAKEFILE_LIST)


list: ## Alias for `make help`.
	@$(MAKE) help


clean: ## Remove build, cache, and packaging artifacts.
	rm -rf *.tar.gz dist *.egg-info *.rpm
	find . -name "*.pyc" -exec rm '{}' ';'
	find . -name "*.pyo" -exec rm '{}' ';'
	find . -name "*.pyd" -exec rm '{}' ';'
	find . -name "__pycache__" -exec rm -rf '{}' ';'
	rm -rf .pytest_cache
	rm -rf build
	rm -rf dist


dist: clean ## Build sdist and wheel.
	@python -m build --sdist --wheel


compile: ## Regenerate requirements.txt from pyproject extras.
	@uv pip compile --extra docs pyproject.toml -o requirements.txt


release: ## Run release helper script.
	@bin/release.sh


docs: ## Build HTML docs and open them locally.
	@echo "Generating docs..."
	@cd doc && rm -rf build && make html
	@open doc/build/html/index.html


napoleon-gate: ## Run docstring quality gate.
	@.venv/bin/python bin/check_napoleon_gate.py


napoleon-gate-strict: ## Run strict docstring quality gate.
	@.venv/bin/python bin/check_napoleon_gate.py --strict


napoleon-gate-baseline: ## Refresh docstring quality baseline file.
	@.venv/bin/python bin/check_napoleon_gate.py --write-baseline


graphify-bare: ## Build local-only graph artifacts without LLM labeling.
	@command -v graphify >/dev/null 2>&1 || uv tool install graphifyy
	@graphify extract . --code-only --no-cluster
	@graphify cluster-only . --no-label


graphify: ## Build full graph, wiki, and browsable artifacts via Bedrock.
	@command -v graphify >/dev/null 2>&1 || uv tool install graphifyy
	@graphify . --wiki --backend=bedrock
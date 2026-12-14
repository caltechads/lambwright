SHELL := /bin/bash
.DEFAULT_GOAL := help

VERSION := 0.1.0
PACKAGE := lambwright
BITBUCKET_WORKSPACE := caltech-imss-ads
BITBUCKET_PROJECT_NAME := infrastructure
BITBUCKET_REPO_LANGUAGE := python
BITBUCKET_REPO_VISIBILITY := private
BITBUCKET_REPO_FORK_POLICY := no_public_forks
BITBUCKET_REPO_MAIN_BRANCH := master
BITBUCKET_SLACK_WEBHOOK_TITLE := Slack
# Set BITBUCKET_SLACK_WEBHOOK_URL in the environment; never commit the URL.
BITBUCKET_SLACK_WEBHOOK_URL ?=


.PHONY: help list clean dist compile release docs-html docs \
	napoleon-gate napoleon-gate-strict napoleon-gate-baseline \
	graphify-bare graphify create-bitbucket-repo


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


docs-html: ## Build HTML docs and open them locally.
	@echo "Generating docs..."
	@cd doc && rm -rf build && make html
	@open doc/build/html/index.html


docs: ## Install deps and build JSON docs tarball.
	@echo "Installing dependencies..."
	@test -d .venv || uv venv
	@uv sync --dev
	@echo "Generating docs..."
	@. .venv/bin/activate && cd doc && rm -rf build && make json
	@cd doc/build && tar zcf docs.tar.gz json
	@mv doc/build/docs.tar.gz .
	@echo "New doc package is in docs.tar.gz"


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


create-bitbucket-repo: ## Create Bitbucket repo and Slack push webhook.
	@command -v bb >/dev/null 2>&1 || { echo "bb not found in PATH" >&2; exit 1; }
	@command -v curl >/dev/null 2>&1 || { echo "curl not found in PATH" >&2; exit 1; }
	@command -v python3 >/dev/null 2>&1 || { echo "python3 not found in PATH" >&2; exit 1; }
	@repo_slug="$(PACKAGE)"; \
	repo_url="git@bitbucket.org:$(BITBUCKET_WORKSPACE)/$$repo_slug.git"; \
	description="$$(python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["description"])')"; \
	if bb repo get --workspace "$(BITBUCKET_WORKSPACE)" "$$repo_slug" >/dev/null 2>&1; then \
		echo "Bitbucket repo already exists: $(BITBUCKET_WORKSPACE)/$$repo_slug" >&2; \
		exit 1; \
	fi; \
	project_key="$$(bb project list --workspace "$(BITBUCKET_WORKSPACE)" --output json | python3 -c 'import json, sys; data = json.load(sys.stdin); items = data if isinstance(data, list) else data.get("projects") or data.get("values") or []; target = "infrastructure"; match = next((item for item in items if (item.get("name") or "").strip().lower() == target), None); print((match or {}).get("key") or (match or {}).get("slug") or ""); raise SystemExit(0 if match else 1)')"; \
	if [[ -z "$$project_key" ]]; then \
		echo "Could not resolve Bitbucket project key for project name '$(BITBUCKET_PROJECT_NAME)'" >&2; \
		exit 1; \
	fi; \
	bb repo create "$$repo_slug" \
		--workspace "$(BITBUCKET_WORKSPACE)" \
		--name "$(PACKAGE)" \
		--project "$$project_key" \
		--description "$$description" \
		--private \
		--main-branch "$(BITBUCKET_REPO_MAIN_BRANCH)" \
		--fork-policy "$(BITBUCKET_REPO_FORK_POLICY)" \
		--language "$(BITBUCKET_REPO_LANGUAGE)"; \
	if [[ -z "$$BITBUCKET_API_USER" || -z "$$BITBUCKET_API_TOKEN" ]]; then \
		echo "BITBUCKET_API_USER and BITBUCKET_API_TOKEN are required to create the Slack webhook" >&2; \
		exit 1; \
	fi; \
	if [[ -z "$(BITBUCKET_SLACK_WEBHOOK_URL)" ]]; then \
		echo "BITBUCKET_SLACK_WEBHOOK_URL is required to create the Slack webhook (set it in the environment)" >&2; \
		exit 1; \
	fi; \
	existing_webhook="$$(curl -fsS -u "$$BITBUCKET_API_USER:$$BITBUCKET_API_TOKEN" "https://api.bitbucket.org/2.0/repositories/$(BITBUCKET_WORKSPACE)/$$repo_slug/hooks" | python3 -c 'import json, sys; data = json.load(sys.stdin); url = "$(BITBUCKET_SLACK_WEBHOOK_URL)"; title = "$(BITBUCKET_SLACK_WEBHOOK_TITLE)"; values = data.get("values", []); print("yes" if any(item.get("description") == title and item.get("url") == url for item in values) else "no")')"; \
	if [[ "$$existing_webhook" == "yes" ]]; then \
		echo "Slack webhook already exists for $(BITBUCKET_WORKSPACE)/$$repo_slug"; \
	else \
		curl -fsS \
			-u "$$BITBUCKET_API_USER:$$BITBUCKET_API_TOKEN" \
			-H "Content-Type: application/json" \
			-X POST \
			"https://api.bitbucket.org/2.0/repositories/$(BITBUCKET_WORKSPACE)/$$repo_slug/hooks" \
			-d "$$(python3 -c 'import json; print(json.dumps({\"description\": \"$(BITBUCKET_SLACK_WEBHOOK_TITLE)\", \"url\": \"$(BITBUCKET_SLACK_WEBHOOK_URL)\", \"active\": True, \"events\": [\"repo:push\"]}))')"; \
	fi; \
	if git remote get-url origin >/dev/null 2>&1; then \
		git remote set-url origin "$$repo_url"; \
	else \
		git remote add origin "$$repo_url"; \
	fi

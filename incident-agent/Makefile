UV ?= uv

.PHONY: install lint fmt test demo run

install:
	$(UV) sync

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .

fmt:
	$(UV) run ruff format .
	$(UV) run ruff check --fix .

test:
	$(UV) run pytest -q

# Scripted fake LLM + recorded HTTP fixtures: no cluster, no Ollama, no network.
demo:
	$(UV) run python -m agent.demo

# Live run on the host against port-forwards (config/local.yaml). Read-only, but it
# needs the cluster and an LLM: check `free -m` first (D-22: no Ollama while kind runs).
run:
	$(UV) run python -m agent.app --config config/local.yaml

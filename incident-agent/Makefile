UV ?= uv

.PHONY: install lint fmt test demo run eval benchmark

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

# Golden incidents + injection suite + gate (accuracy >= 80 %, faithfulness >= 90 %).
# LLM=fake checks the harness; LLM=ollama|openrouter scores a real model.
LLM ?= fake
eval:
	$(UV) run python -m evals.run --llm $(LLM)

# Model benchmark. Ollama runs are refused while kind runs (D-22).
PROVIDER ?= ollama
MODELS ?= qwen3:4b
benchmark:
	$(UV) run python -m evals.benchmark --provider $(PROVIDER) --models $(MODELS)

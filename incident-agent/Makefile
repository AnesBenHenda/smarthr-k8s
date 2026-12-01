UV ?= uv

.PHONY: install lint fmt test demo run eval benchmark requirements image push kind-load mail-test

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

# Sends ONE labelled test mail with the real SMTP env (D-49). Run by a human only.
# Reads SMTP_*/MAIL_* from the environment or the git-ignored mail.local.env.
mail-test:
	$(UV) run python -m agent.mailtest

# Model benchmark. Ollama runs are refused while kind runs (D-22).
PROVIDER ?= ollama
MODELS ?= qwen3:4b
benchmark:
	$(UV) run python -m evals.benchmark --provider $(PROVIDER) --models $(MODELS)

# Hashed requirements for the image, exported from uv.lock.
requirements:
	$(UV) export --frozen --no-dev --format requirements-txt -o requirements.txt -q

# Image tag = short Git SHA of the committed source (never latest). Refuses a dirty tree.
TAG ?= $(shell git rev-parse --short=7 HEAD)
# D-55: dev pulls the image from Docker Hub (public repo); `make kind-load` stays as an
# offline fallback. Both names point at the same build.
IMAGE_REPO ?= docker.io/anesbhd/incident-agent
image:
	@git diff --quiet HEAD -- . || (echo "commit incident-agent/ first: the tag must match the source"; exit 1)
	docker build -t incident-agent:$(TAG) -t $(IMAGE_REPO):$(TAG) .

# Publishes the image (public on Docker Hub): it holds agent/, prompts/, corpus/ and
# config/ only, no keys (Dockerfile COPY lines, .dockerignore). Needs `docker login`.
push:
	docker push $(IMAGE_REPO):$(TAG)

# Loads the image into the kind cluster named "smarthr" (context kind-smarthr).
# KIND_NODES limits the load to running nodes (smarthr-worker2 is stopped).
KIND_CLUSTER ?= smarthr
KIND_NODES ?= smarthr-control-plane,smarthr-worker
kind-load:
	kind load docker-image incident-agent:$(TAG) --name $(KIND_CLUSTER) $(if $(KIND_NODES),--nodes $(KIND_NODES))

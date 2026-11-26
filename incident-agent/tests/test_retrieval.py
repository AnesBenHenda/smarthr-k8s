"""BM25 retrieval over the postmortem corpus (Phase 3), tested apart from the LLM."""

from pathlib import Path

import pytest
import yaml

from agent.config import AGENT_ROOT, Settings
from agent.investigator import report_from_answer
from agent.models import Alert
from agent.retrieval import SECTIONS, BM25Retriever, parse_postmortem, tokenize
from agent.runtime import build_retriever
from agent.tools import Toolbox

CORPUS = AGENT_ROOT / "corpus"
PAIRS = yaml.safe_load((AGENT_ROOT / "evals" / "retrieval_pairs.yaml").read_text())


@pytest.fixture(scope="module")
def retriever() -> BM25Retriever:
    r = build_retriever(Settings())
    assert isinstance(r, BM25Retriever)
    return r


def test_corpus_shape() -> None:
    files = sorted(p for p in CORPUS.glob("pm-*.md"))
    assert 12 <= len(files) <= 15
    for f in files:
        pm = parse_postmortem(f)
        assert all(pm.sections[s] for s in SECTIONS)
        assert pm.header.get("origin") in {"real", "synthetic"}, f.name
        assert pm.header.get("alerts") is not None and pm.header.get("services"), f.name


def test_every_pair_targets_a_real_file() -> None:
    names = {p.name for p in CORPUS.glob("pm-*.md")}
    assert {p["expect"] for p in PAIRS["pairs"]} <= names


def test_hit_rates(retriever: BM25Retriever) -> None:
    at1 = at3 = 0
    for pair in PAIRS["pairs"]:
        ids = [h.doc_id for h in retriever.search(pair["query"], 3)]
        at1 += bool(ids) and ids[0] == pair["expect"]
        at3 += pair["expect"] in ids
    n = len(PAIRS["pairs"])
    assert at1 / n >= 0.8, f"hit@1 {at1}/{n}"
    assert at3 == n, f"hit@3 {at3}/{n}"


@pytest.mark.parametrize("query", PAIRS["negatives"])
def test_unrelated_queries_return_nothing(retriever: BM25Retriever, query: str) -> None:
    assert retriever.search(query, 3) == []


def test_tokenize_splits_identifiers() -> None:
    toks = tokenize("SmarthrPodOOMKilled exit=137 the restarts")
    assert {"smarthrpodoomkill", "pod", "oom", "kill", "137", "restart"} <= set(toks)
    assert "the" not in toks


def test_version_tracks_content(tmp_path: Path) -> None:
    src = CORPUS / "pm-001-employee-oomkilled-export.md"
    (tmp_path / src.name).write_text(src.read_text())
    v1 = BM25Retriever.from_dir(tmp_path).version
    (tmp_path / src.name).write_text(src.read_text().replace("192Mi", "256Mi"))
    assert BM25Retriever.from_dir(tmp_path).version != v1


def test_missing_section_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "pm-x.md"
    bad.write_text("# t\n\n## Symptoms\nx\n\n## Cause\ny\n")
    with pytest.raises(ValueError, match="fix"):
        parse_postmortem(bad)


async def test_search_tool_output(retriever: BM25Retriever, settings: Settings) -> None:
    box = Toolbox(settings, None, retriever)  # type: ignore[arg-type]
    assert "search_postmortems" in [s["function"]["name"] for s in box.schemas()]
    res = await box.call("search_postmortems", {"query": "OOMKilled exit 137 memory limit"})
    assert res.ok and "pm-001-employee-oomkilled-export.md" in res.output
    assert "not evidence" in res.output and f"index {retriever.version}" in res.output
    none = await box.call("search_postmortems", {"query": "printer toner"})
    assert none.ok and none.output.startswith("no past incident")
    bad = await box.call("search_postmortems", {"query": ""})
    assert not bad.ok


def test_search_tool_hidden_when_disabled(settings: Settings) -> None:
    box = Toolbox(settings, None)  # type: ignore[arg-type]
    assert "search_postmortems" not in [s["function"]["name"] for s in box.schemas()]


def test_invented_postmortem_citation_dropped() -> None:
    alert = Alert(labels={"alertname": "SmarthrPodOOMKilled", "namespace": "dev"})
    answer = (
        '{"summary": "s", "probable_cause": "c", "confidence": "high", '
        '"evidence": [{"tool": "get_pod_status", "finding": "OOMKilled"}], '
        '"suggested_fix": "f", "postmortems": ["pm-001-employee-oomkilled-export.md", '
        '"pm-999-made-up.md"]}'
    )
    search_output = "- pm-001-employee-oomkilled-export.md (score 8.2, matched cause): ..."
    fields, note = report_from_answer(alert, answer, {"get_pod_status"}, search_output)
    assert fields["postmortems"] == ["pm-001-employee-oomkilled-export.md"]
    assert "dropped 1 postmortem" in note

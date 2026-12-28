"""The knowledge index: ingestion, incremental updates, and finding-level retrieval."""
import csv
import io
import json
from pathlib import Path

import pytest

from models.domain import Answer, AssessmentScope
from services import knowledge as module
from services.datasets import MAX_TEXT_CHARS, Datasets, extract_text, unwrap_lines
from services.embeddings import MODEL_DIRECTORY, Embedder, WordPiece
from services.evaluator import KnowledgeBase, RuleEvaluator
from services.knowledge import BUILT_IN, KnowledgeIndex, dataset_passages
from services.storage import PersistentWorkspace

LABELLED = Path(__file__).parent / "fixtures" / "labelled_findings.csv"


class CountingEmbedder(Embedder):
    def __init__(self):
        super().__init__()
        self.texts = []

    def embed(self, texts):
        self.texts += texts
        return super().embed(texts)


@pytest.fixture()
def setup(tmp_path):
    workspace, kb = PersistentWorkspace(tmp_path / "db"), KnowledgeBase()
    return workspace, Datasets(workspace), KnowledgeIndex(workspace, kb, CountingEmbedder()), kb


def assess(kb, service_id=None, answer=Answer.NO):
    scope = AssessmentScope(mode="single", service_id=service_id) if service_id else AssessmentScope()
    return RuleEvaluator(kb).evaluate("Test", {q.id: answer if q.kind == "control" else Answer.YES for q in kb.scope_questions(scope)}, scope)


def excerpts(evidence, risk_id):
    return [item.excerpt for item in evidence[risk_id] if item.source_type == "dataset"]


def test_tokenizer_matches_the_reference_ids():
    # Expected IDs come from the model's own tokenizer.json.
    tokenizer = WordPiece(MODEL_DIRECTORY / "vocab.txt")
    assert tokenizer.encode("hello world") == [101, 7592, 2088, 102]
    assert tokenizer.encode("Café") == tokenizer.encode("cafe")
    assert len(tokenizer.encode("word " * 1000)) == 256
    assert tokenizer.encode("a" * 150) == [101, 100, 102]


def test_meaning_matters_without_shared_words():
    vectors = Embedder().embed(["Files can be read by anyone on the internet", "Publicly exposed object storage", "Recipes for chocolate cake"])
    assert vectors.shape == (3, 384)
    assert vectors[0] @ vectors[1] > vectors[0] @ vectors[2] + 0.1
    assert abs(float(vectors[0] @ vectors[0]) - 1) < 1e-5


def test_unchanged_sources_are_never_embedded_again(setup):
    workspace, datasets, index, kb = setup
    first = datasets.add("a.md", b"Amazon S3 buckets left public through ACLs expose website uploads to everyone.")
    assert index.refresh() and index.pending() == []
    count = len(index.embedder.texts)
    assert index.refresh() and len(index.embedder.texts) == count
    datasets.add("b.md", b"Amazon RDS instances should never be reachable from the public internet at all.")
    assert index.refresh() and len(index.embedder.texts) == count + 1    # Only the new passage.
    assert KnowledgeIndex(workspace, kb).pending() == []                  # The index survives a restart.
    assert index.refresh(force=first["id"]) and len(index.embedder.texts) == count + 2
    assert index.refresh(force="all") and len(index.embedder.texts) > count * 2


def test_indexing_resumes_after_running_out_of_time(setup):
    _, datasets, index, _ = setup
    datasets.add("many.csv", ("title,provider\n" + "\n".join(f"S3 bucket number {n} is publicly readable,AWS" for n in range(150))).encode())
    assert index.refresh(seconds=0) is False and index.pending()
    assert index.refresh() is True and index.pending() == []
    assert max(state["passages"] for state in index.status().values()) == 150


def test_a_new_pipeline_version_reindexes_everything(setup, monkeypatch):
    workspace, _, index, kb = setup
    index.refresh()
    monkeypatch.setattr(module, "PIPELINE_VERSION", "passages-2/other")
    newer = KnowledgeIndex(workspace, kb)
    assert newer.pending() == [BUILT_IN]
    assert newer.refresh() and newer.pending() == []


def test_switched_off_and_deleted_datasets_are_not_retrieved(setup):
    workspace, datasets, index, kb = setup
    note = datasets.add("a.md", b"Amazon S3 buckets left public through ACLs expose website uploads to everyone.")
    index.refresh()
    result = assess(kb, "s3")
    assert excerpts(index.retrieve(result), "s3_2")
    datasets.update(note["id"], active=False)
    assert not excerpts(index.retrieve(result), "s3_2")
    datasets.update(note["id"], active=True)
    assert excerpts(index.retrieve(result), "s3_2")
    datasets.delete(note["id"])
    assert not excerpts(index.retrieve(result), "s3_2")
    with workspace._transaction() as connection:
        assert connection.execute("SELECT COUNT(*) FROM knowledge_passages WHERE source_id=?", (note["id"],)).fetchone()[0] == 0


def test_passages_keep_their_place_in_the_file(setup):
    jsonl = b"\n".join([b'{"id":"V-1","description":"Publicly accessible S3 bucket.","cloud_provider":"AWS","poc":"aws s3 ls"}',
                        b'{"id":"V-2","description":"Azure Blob Storage is public.","cloud_provider":"Azure"}'])
    passages, skipped = dataset_passages("v.jsonl", jsonl.decode(), jsonl)
    assert [(p.locator, p.text) for p in passages] == [("Record 1 (V-1)", "Publicly accessible S3 bucket.")] and skipped == 1
    notes = "## Buckets\n\nKeep Block Public Access enabled on every Amazon S3 bucket in the account.\n"
    passages, _ = dataset_passages("notes.md", notes, notes.encode())
    assert passages[0].locator == "Section “Buckets”"


def test_pdf_passages_carry_page_numbers(monkeypatch):
    monkeypatch.setattr(module, "pdf_pages", lambda data: ["Cover page", "Keep Block Public Access enabled on every bucket that the\nwebsite uses for uploads."])
    passages, _ = dataset_passages("guide.pdf", "", b"%PDF-1.7")
    assert [(p.locator, p.text) for p in passages] == [("Page 2", "Keep Block Public Access enabled on every bucket that the website uses for uploads.")]


def test_wrapped_lines_are_joined_but_lists_are_not():
    assert unwrap_lines("Keep Block Public Access enabled on every bucket and\nreview the policy.") == "Keep Block Public Access enabled on every bucket and review the policy."
    listed = "- keep bucket versioning on for all website uploads\n- never grant wildcards"
    assert unwrap_lines(listed) == listed


def test_retrieval_is_per_finding_and_keeps_off_topic_passages_out(setup):
    _, datasets, index, kb = setup
    datasets.add("s3.csv", b"""title,provider
Publicly accessible S3 bucket exposing sensitive data.,AWS
S3 bucket without versioning allows permanent deletion of objects.,AWS
S3 bucket without server access logging or CloudTrail data events.,AWS
EKS cluster API server endpoint open to the public.,AWS
RDS instance publicly accessible from the internet.,AWS
GCP storage bucket publicly readable.,GCP
""")
    index.refresh()
    evidence = index.retrieve(assess(kb, "s3"))
    assert excerpts(evidence, "s3_2") == ["Publicly accessible S3 bucket exposing sensitive data."]
    assert "S3 bucket without versioning allows permanent deletion of objects." in excerpts(evidence, "s3_5")
    assert "S3 bucket without server access logging or CloudTrail data events." in excerpts(evidence, "s3_4")
    everything = " ".join(item.excerpt for items in evidence.values() for item in items)
    assert "EKS" not in everything and "RDS" not in everything and "GCP" not in everything
    for items in evidence.values():
        assert [item.ref for item in items] == [f"K{n}" for n in range(1, len(items) + 1)]
        assert all(item.similarity >= module.MIN_SIMILARITY for item in items)


def test_built_in_guidance_never_borrows_a_neighbouring_finding(setup):
    _, _, index, kb = setup
    index.refresh()
    result = assess(kb)
    evidence = index.retrieve(result)
    for service in result.recommendations:
        for risk in service.risks:
            for item in evidence[risk.id]:
                assert item.source == "Advisory rule matrix"
                assert not item.locator.startswith(f"Rule {service.service_id}_")
                assert not item.locator.startswith("Checklist guidance:") or item.locator.endswith(risk.source_question_id)


def test_retrieval_quality_on_labelled_records(setup):
    """Guards the thresholds: short records about 11 services, each labelled with the finding it belongs to."""
    _, datasets, index, kb = setup
    rows = list(csv.DictReader(LABELLED.open(encoding="utf-8")))
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, ["description", "category", "cloud_provider"], extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    datasets.add("labelled.csv", buffer.getvalue().encode())
    index.refresh()
    expected = {row["description"]: row["expected"] for row in rows}
    placed = [(risk_id, text) for risk_id, items in index.retrieve(assess(kb)).items() for text in excerpts({risk_id: items}, risk_id)]
    right = [text for risk_id, text in placed if expected[text] == risk_id]
    assert not [text for _, text in placed if not expected[text]], "a passage about an uncovered service was used"
    assert len(right) / len(placed) >= 0.8
    assert len(set(right)) / sum(1 for label in expected.values() if label) >= 0.8


@pytest.mark.parametrize("name", ["large.jsonl", "large.json"])
def test_a_json_file_longer_than_the_stored_text_is_still_read_as_records(name):
    records = [{"id": f"V{n}", "description": f"S3 bucket number {n} is open to anonymous visitors. " + "Extra detail. " * 60} for n in range(2000)]
    data = ("\n".join(map(json.dumps, records)) if name.endswith("l") else json.dumps(records)).encode()
    text, _ = extract_text(name, data)
    assert len(text) == MAX_TEXT_CHARS
    passages, skipped = dataset_passages(name, text, data)
    assert (len(passages), skipped) == (2000, 0)
    assert passages[-1].locator == "Record 2000 (V1999)" and "{" not in passages[-1].text

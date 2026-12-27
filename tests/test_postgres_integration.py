"""Optional real PostgreSQL roundtrip. Use a disposable database only."""
import os
import pytest
from services.postgres_storage import PostgresWorkspace

@pytest.mark.skipif(not os.environ.get('BALLAN_TEST_DATABASE_URL'),reason='No disposable PostgreSQL test database configured')
def test_postgres_persistence_and_cascade():
    workspace = PostgresWorkspace(os.environ['BALLAN_TEST_DATABASE_URL'])
    folder = workspace.create_folder('Postgres integration test')
    record = workspace.create_assessment('Roundtrip', {'mode':'single','service_id':'s3'}, folder['id'])
    reopened = PostgresWorkspace(os.environ['BALLAN_TEST_DATABASE_URL'])
    assert reopened.get_assessment(record['id'])['folder_id'] == folder['id']
    assert reopened.delete_folder(folder['id'],1)['deleted_assessments'] == 1
    assert workspace.get_assessment(record['id']) is None


@pytest.mark.skipif(not os.environ.get('BALLAN_TEST_DATABASE_URL'),reason='No disposable PostgreSQL test database configured')
def test_postgres_knowledge_index_roundtrip():
    from models.domain import Answer, AssessmentScope
    from services.datasets import Datasets
    from services.evaluator import KnowledgeBase, RuleEvaluator
    from services.knowledge import KnowledgeIndex
    workspace, kb = PostgresWorkspace(os.environ['BALLAN_TEST_DATABASE_URL']), KnowledgeBase()
    datasets = Datasets(workspace)
    dataset = datasets.add('notes.md', b'Amazon S3 buckets left public through ACLs expose website uploads. Keep Block Public Access on.')
    try:
        assert KnowledgeIndex(workspace, kb).refresh()
        index = KnowledgeIndex(workspace, kb)
        assert index.pending() == []
        scope = AssessmentScope(mode='single', service_id='s3')
        result = RuleEvaluator(kb).evaluate('Test', {q.id: Answer.NO for q in kb.scope_questions(scope)}, scope)
        assert index.retrieve(result)['s3_2'][0].source_id == dataset['id']
    finally:
        datasets.delete(dataset['id'])


class _FakeConnection:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, statement, parameters=()):
        self.log.append(statement)

        class _Cursor:
            def fetchone(self):
                return None

            def fetchall(self):
                return []
        return _Cursor()


def test_postgres_connection_is_pooler_safe_and_locks_tables(monkeypatch):
    """Supabase's transaction pooler needs prepared statements off; every table gets RLS."""
    import psycopg
    calls, log = [], []

    def fake_connect(url, **kwargs):
        calls.append(kwargs)
        return _FakeConnection(log)

    monkeypatch.setattr(psycopg, "connect", fake_connect)
    PostgresWorkspace("postgresql://user:secret@pooler.example.com:6543/postgres")
    assert calls and all(kwargs["prepare_threshold"] is None for kwargs in calls)
    for table in ("users", "sessions", "folders", "assessments", "reports", "datasets", "knowledge_sources", "knowledge_passages"):
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in log
    assert any("REVOKE ALL ON ALL TABLES IN SCHEMA aws_ballan FROM anon" in statement for statement in log)

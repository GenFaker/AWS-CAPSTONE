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

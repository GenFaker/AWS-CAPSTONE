"""Folder rename/removal and record moves preserve assessment history."""
import pytest
from fastapi.testclient import TestClient
from app import create_app

@pytest.fixture()
def client(tmp_path):
    app = create_app(tmp_path / 'web')
    with TestClient(app, base_url='http://127.0.0.1', headers={'X-Advisory-Token':app.state.api_token}) as client:
        yield client

def folder(client, name):
    response = client.post('/api/folders', json={'name':name})
    assert response.status_code == 201
    return response.json()

def assessment(client, folder):
    return client.post('/api/assessments', json={'title':'Security review','folder_id':folder['id'],'scope':{'mode':'single','service_id':'s3'}}).json()

def test_rename_requires_current_revision_and_valid_name(client):
    item = folder(client, 'Before')
    url = '/api/folders/' + item['id']
    assert client.patch(url, json={'name':' ', 'revision':1}).status_code == 422
    renamed = client.patch(url, json={'name':'After', 'revision':1})
    assert renamed.status_code == 200
    assert renamed.json()['name'] == 'After'
    assert renamed.json()['revision'] == 2
    assert client.patch(url, json={'name':'Stale', 'revision':1}).status_code == 409
    assert client.request('DELETE', url, json={'revision':1}).status_code == 409

def test_empty_folder_deletion(client):
    item = folder(client, 'Empty')
    assert client.request('DELETE','/api/folders/'+item['id'],json={'revision':1}).status_code == 200
    assert client.get('/api/workspace').json()['folders'] == []

def test_nonempty_delete_removes_assessments_and_reports(client):
    source, target = folder(client, 'Source'), folder(client, 'Target')
    record = assessment(client, source)
    preserved = assessment(client, target)
    knowledge = client.get('/api/knowledge').json()
    answers = {q['id']:'yes' for q in knowledge['questions'] if q['category'] == 'storage'}
    record = client.put('/api/assessments/'+record['id'], json={'title':record['title'],'answers':answers,'revision':record['revision']}).json()
    response = client.post('/api/evaluate', json={'assessment_id':record['id'],'revision':record['revision'],'title':record['title'],'answers':answers,'scope':record['scope']})
    assert response.status_code == 200, response.text
    handle = response.json()['handle']
    url = '/api/folders/'+source['id']
    assert client.request('DELETE',url,json={'revision':99}).status_code == 409
    assert client.get('/api/reports/'+handle).status_code == 200
    response = client.request('DELETE',url,json={'revision':1})
    assert response.status_code == 200
    assert response.json()['deleted_assessments'] == 1
    assert client.get('/api/assessments/'+record['id']).status_code == 404
    assert client.get('/api/reports/'+handle).status_code == 404
    assert client.get('/api/reports/'+handle+'/export').status_code == 404
    assert client.get('/api/assessments/'+preserved['id']).status_code == 200
    assert client.request('DELETE',url,json={'revision':1}).status_code == 404
    workspace = client.get('/api/workspace').json()
    assert len(workspace['folders']) == 1
    assert [a['id'] for a in workspace['assessments']] == [preserved['id']]
    # Reopening storage cannot recover the deleted children.
    from services.storage import PersistentWorkspace
    reopened = PersistentWorkspace(client.app.state.workspace.directory)
    assert reopened.get_assessment(record['id']) is None
    assert reopened.get_report(handle) is None
    assert len(reopened.list_folders()) == 1

def test_move_rejects_stale_revision_and_missing_destination(client):
    source, target = folder(client, 'Source'), folder(client, 'Target')
    record = assessment(client, source)
    url = '/api/assessments/'+record['id']+'/folder'
    assert client.patch(url,json={'folder_id':'missing','revision':1}).status_code == 404
    response = client.patch(url,json={'folder_id':target['id'],'revision':1})
    assert response.status_code == 200
    assert response.json()['folder_id'] == target['id']
    assert client.patch(url,json={'folder_id':source['id'],'revision':1}).status_code == 409

def test_web_data_is_isolated_from_desktop(monkeypatch, tmp_path):
    monkeypatch.setenv('AEGIS_DATA_DIR',str(tmp_path/'desktop'))
    monkeypatch.setenv('AEGIS_WEB_DATA_DIR',str(tmp_path/'web'))
    app = create_app()
    assert app.state.workspace.directory == (tmp_path/'web').resolve()
    assert not (tmp_path/'desktop').exists()

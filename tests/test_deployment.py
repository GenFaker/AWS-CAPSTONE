"""Online mode fails closed and preserves the local API boundary."""
import base64
import pytest
from fastapi.testclient import TestClient
from app import create_app
from services.deployment import DeploymentSettings
from services.storage import PersistentWorkspace

@pytest.fixture
def online(monkeypatch, tmp_path):
    values = {'BALLAN_DEPLOYMENT':'online','BALLAN_PUBLIC_ORIGIN':'https://ballan.example',
              'DATABASE_URL':'postgresql://unused/db','BALLAN_ADMIN_USER':'student',
              'BALLAN_ADMIN_PASSWORD':'private-password-12345','BALLAN_SESSION_SECRET':'s'*40}
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    import services.postgres_storage
    monkeypatch.setattr(services.postgres_storage, 'PostgresWorkspace', lambda url: PersistentWorkspace(tmp_path/'online'))
    return values

def test_deployment_requires_storage_and_credentials(monkeypatch):
    monkeypatch.setenv('VERCEL','1')
    for key in ('BALLAN_PUBLIC_ORIGIN','DATABASE_URL','BALLAN_ADMIN_USER','BALLAN_ADMIN_PASSWORD','BALLAN_SESSION_SECRET'):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(RuntimeError, match='HTTPS'):
        DeploymentSettings.from_environment()
    monkeypatch.setenv('BALLAN_PUBLIC_ORIGIN','https://ballan.example')
    with pytest.raises(RuntimeError, match='PostgreSQL'):
        DeploymentSettings.from_environment()

def test_online_auth_origin_and_persistent_token(online):
    app = create_app()
    other = create_app()
    assert app.state.api_token == other.state.api_token == online['BALLAN_SESSION_SECRET']
    with TestClient(app,base_url='https://ballan.example') as client:
        response = client.get('/')
        assert response.status_code == 401
        assert 'Basic' in response.headers['www-authenticate']
        assert client.get('/api/workspace').status_code == 401
        assert client.get('/',auth=('student','wrong')).status_code == 401
        client.auth = ('student', online['BALLAN_ADMIN_PASSWORD'])
        assert client.get('/').status_code == 200
        assert client.get('/api/workspace').status_code == 403
        client.headers['X-Advisory-Token'] = online['BALLAN_SESSION_SECRET']
        assert client.get('/api/workspace').status_code == 200
        assert client.post('/api/folders',headers={'Origin':'https://evil.example'},json={'name':'Bad'}).status_code == 403
        assert client.get('/api/workspace',headers={'Host':'evil.example'}).status_code == 403
        response = client.post('/api/folders',headers={'Origin':'https://ballan.example'},json={'name':'Saved online'})
        assert response.status_code == 201
        assert client.post('/api/evaluate',json={'answers':{}}).status_code == 422
        assert online['BALLAN_ADMIN_PASSWORD'] not in response.text
        assert online['DATABASE_URL'] not in response.text

@pytest.mark.parametrize('origin',['http://ballan.example','https://ballan.example/path','https://user:pass@ballan.example','https://ballan.example?secret=yes'])
def test_origin_must_be_exact_https_origin(online, monkeypatch, origin):
    monkeypatch.setenv('BALLAN_PUBLIC_ORIGIN',origin)
    with pytest.raises(RuntimeError):
        DeploymentSettings.from_environment()

def test_malformed_basic_authorization_does_not_crash(online):
    config = DeploymentSettings.from_environment()
    for value in ('', 'Bearer token', 'Basic !!!', 'Basic '+base64.b64encode(b'no-colon').decode()):
        assert not config.authorized(value)

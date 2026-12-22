import pytest
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
from app.storage import Database
from app.security import initialize_admin

@pytest.fixture
def app_env(tmp_path):
    # Unit fixtures deliberately have no real weights; real BGE is exercised in isolated scenarios.
    settings=Settings(_env_file=None,database_path=tmp_path/'test.sqlite3',attachments_dir=tmp_path/'attachments',embedding_model_path=tmp_path/'missing-model',allowed_origins=['http://testserver'],text_api_key=None,deepseek_api_key=None)
    db=Database(settings.database_path);db.migrate()
    app=create_app(settings,db)
    with TestClient(app,headers={'Origin':'http://testserver'}) as client:
        yield client,db,settings,app
    db.close()

@pytest.fixture
def admin_env(app_env):
    client,db,settings,app=app_env
    initialize_admin(db,'only-for-isolated-tests-123')
    assert client.post('/api/admin/login',json={'password':'only-for-isolated-tests-123'}).status_code==200
    return app_env

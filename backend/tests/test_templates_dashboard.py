from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.core.database import Base, get_db
from app.main import app


def test_template_crud_and_dashboard_summary():
    engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session=sessionmaker(bind=engine,autoflush=False)
    def override_db():
        db=Session()
        try: yield db
        finally: db.close()
    app.dependency_overrides[get_db]=override_db
    try:
        with TestClient(app) as client:
            created=client.post("/api/v1/templates",json={"name":"Welcome","subject":"Hello","html_body":"<p>Hi</p>","text_body":"Hi"})
            assert created.status_code==200
            template=created.json()
            assert template["subject"]=="Hello"
            listed=client.get("/api/v1/templates")
            assert len(listed.json())==1
            updated=client.put(f"/api/v1/templates/{template['id']}",json={"name":"Welcome v2","subject":"Hi","html_body":"<p>Hello</p>","text_body":"Hello"})
            assert updated.json()["name"]=="Welcome v2"
            assert client.get("/api/v1/dashboard/summary").status_code==200
            assert client.delete(f"/api/v1/templates/{template['id']}").status_code==204
    finally:
        app.dependency_overrides.clear();engine.dispose()

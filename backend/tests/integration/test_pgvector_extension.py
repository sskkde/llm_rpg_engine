import os
import re
import uuid

import pytest
from sqlalchemy.engine import make_url

pytestmark = pytest.mark.integration


def _phase1_database_url():
    """Read and strictly validate the dedicated PHASE1 PostgreSQL target."""
    required = os.getenv("PHASE1_REQUIRE_POSTGRES") == "1"
    raw_url = os.getenv("PHASE1_TEST_DATABASE_URL")
    if not raw_url:
        if required:
            pytest.fail("PHASE1_REQUIRE_POSTGRES=1 requires PHASE1_TEST_DATABASE_URL", pytrace=False)
        pytest.skip("pgvector tests require PHASE1_TEST_DATABASE_URL")

    try:
        database_url = make_url(raw_url)
    except Exception:
        pytest.fail("PHASE1_TEST_DATABASE_URL must be a valid SQLAlchemy URL", pytrace=False)

    if database_url.get_backend_name() != "postgresql":
        pytest.fail("PHASE1_TEST_DATABASE_URL must use PostgreSQL", pytrace=False)
    if database_url.drivername != "postgresql+psycopg2":
        pytest.fail("PHASE1_TEST_DATABASE_URL must explicitly use psycopg2", pytrace=False)
    if (database_url.host or "").lower() not in {"127.0.0.1", "localhost", "::1"}:
        pytest.fail("PHASE1_TEST_DATABASE_URL must target loopback", pytrace=False)
    if database_url.port != 55432:
        pytest.fail("PHASE1_TEST_DATABASE_URL must target port 55432", pytrace=False)
    database_name = database_url.database or ""
    if database_name != "phase1_test" and not re.fullmatch(r"mvp_e2e_test_[0-9a-f]{32}", database_name):
        pytest.fail("PHASE1_TEST_DATABASE_URL must target phase1_test or an owned isolated MVP E2E test database", pytrace=False)
    return database_url


def _psycopg2_dsn(database_url):
    """Render a psycopg2-compatible DSN without logging its credentials."""
    return database_url.set(drivername="postgresql").render_as_string(hide_password=False)


def is_postgres_available() -> bool:
    if not os.getenv("PHASE1_TEST_DATABASE_URL"):
        if os.getenv("PHASE1_REQUIRE_POSTGRES") == "1":
            pytest.fail("PHASE1_REQUIRE_POSTGRES=1 requires PHASE1_TEST_DATABASE_URL", pytrace=False)
        return False
    database_url = _phase1_database_url()
    try:
        import psycopg2
        connection = psycopg2.connect(_psycopg2_dsn(database_url))
        connection.close()
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def postgres_skip():
    required = os.getenv("PHASE1_REQUIRE_POSTGRES") == "1"
    base_url = _phase1_database_url()
    if not is_postgres_available():
        if required:
            pytest.fail("PHASE1_TEST_DATABASE_URL is unreachable or psycopg2 is unavailable", pytrace=False)
        pytest.skip("PHASE1 PostgreSQL test database is unavailable")

    from sqlalchemy import create_engine, text

    database_name = f"mvp_vector_test_{uuid.uuid4().hex}"
    admin_engine = create_engine(base_url, echo=False)
    test_engine = None
    database_created = False
    test_url = base_url.set(database=database_name)
    try:
        try:
            with admin_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                connection.execute(text(f'CREATE DATABASE "{database_name}"'))
            database_created = True
        except Exception:
            pytest.fail("Could not create an isolated PHASE1 pgvector test database", pytrace=False)

        test_engine = create_engine(test_url, echo=False)
        extension_available = False
        try:
            with test_engine.begin() as connection:
                connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            with test_engine.connect() as connection:
                extension_available = bool(connection.execute(text(
                    "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"
                )).scalar())
        except Exception:
            pytest.fail(
                "Could not create or verify pgvector extension in the isolated PHASE1 test database",
                pytrace=False,
            )
        if not extension_available:
            pytest.fail("pgvector extension is unavailable in the isolated PHASE1 test database", pytrace=False)

        try:
            from llm_rpg.storage.database import Base
            Base.metadata.create_all(bind=test_engine)
        except Exception:
            pytest.fail("Could not create metadata in the isolated PHASE1 test database", pytrace=False)

        yield test_url
    finally:
        if test_engine is not None:
            test_engine.dispose()
        if database_created:
            with admin_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{database_name}" WITH (FORCE)'))
        admin_engine.dispose()


@pytest.fixture
def pgvector_db(postgres_skip):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(postgres_skip, echo=False)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.mark.pgvector
class TestPgvectorExtension:
    def test_pgvector_extension_available(self, postgres_skip):
        import psycopg2
        database_url = _psycopg2_dsn(postgres_skip)
        conn = psycopg2.connect(database_url)
        cur = conn.cursor()
        cur.execute("SELECT * FROM pg_extension WHERE extname = 'vector'")
        result = cur.fetchone()
        cur.close()
        conn.close()
        
        assert result is not None

    def test_vector_type_operations(self, postgres_skip):
        import psycopg2
        from pgvector.psycopg2 import register_vector
        
        database_url = _psycopg2_dsn(postgres_skip)
        conn = psycopg2.connect(database_url)
        register_vector(conn)
        
        cur = conn.cursor()
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
        
        cur.execute("DROP TABLE IF EXISTS test_vectors")
        cur.execute("CREATE TABLE test_vectors (id serial PRIMARY KEY, embedding vector(3))")
        
        cur.execute("INSERT INTO test_vectors (embedding) VALUES (%s), (%s), (%s)",
                    ([1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [1.1, 2.1, 3.1]))
        conn.commit()
        
        cur.execute("SELECT * FROM test_vectors ORDER BY embedding <-> CAST(%s AS vector) LIMIT 1",
                    ([1.0, 2.0, 3.0],))
        result = cur.fetchone()
        
        cur.execute("DROP TABLE test_vectors")
        conn.commit()
        cur.close()
        conn.close()
        
        assert result is not None
        assert result[0] == 1

    def test_vector_distance_operations(self, postgres_skip):
        import psycopg2
        from pgvector.psycopg2 import register_vector
        
        database_url = _psycopg2_dsn(postgres_skip)
        conn = psycopg2.connect(database_url)
        register_vector(conn)
        
        cur = conn.cursor()
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
        
        cur.execute("DROP TABLE IF EXISTS test_distances")
        cur.execute("CREATE TABLE test_distances (id serial PRIMARY KEY, embedding vector(3))")
        
        cur.execute("INSERT INTO test_distances (embedding) VALUES (%s), (%s)",
                    ([1.0, 0.0, 0.0], [0.0, 1.0, 0.0]))
        conn.commit()
        
        cur.execute("SELECT embedding <=> CAST(%s AS vector) as distance FROM test_distances ORDER BY distance",
                    ([1.0, 0.0, 0.0],))
        results = cur.fetchall()
        
        cur.execute("DROP TABLE test_distances")
        conn.commit()
        cur.close()
        conn.close()
        
        assert len(results) == 2
        assert results[0][0] == 0.0

    def test_vector_index_creation(self, postgres_skip):
        import psycopg2
        
        database_url = _psycopg2_dsn(postgres_skip)
        conn = psycopg2.connect(database_url)
        cur = conn.cursor()
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
        
        cur.execute("DROP TABLE IF EXISTS test_index_vectors")
        cur.execute("CREATE TABLE test_index_vectors (id serial PRIMARY KEY, embedding vector(384))")
        cur.execute("CREATE INDEX ON test_index_vectors USING ivfflat (embedding vector_l2_ops)")
        conn.commit()
        
        cur.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'test_index_vectors'")
        result = cur.fetchone()
        
        cur.execute("DROP TABLE test_index_vectors")
        conn.commit()
        cur.close()
        conn.close()
        
        assert result is not None

    def test_memory_fact_with_embedding(self, pgvector_db):
        from llm_rpg.storage.repositories import MemoryFactRepository
        from llm_rpg.storage.models import SessionModel, UserModel, WorldModel
        
        db = pgvector_db
        
        world = WorldModel(code="test_world", name="Test World")
        db.add(world)
        db.commit()
        
        user = UserModel(username=f"test_{uuid.uuid4().hex[:8]}", email="test@test.com")
        db.add(user)
        db.commit()
        
        session = SessionModel(user_id=user.id, world_id=world.id)
        db.add(session)
        db.commit()
        
        repo = MemoryFactRepository(db)
        fact_data = {
            "session_id": session.id,
            "fact_type": "knowledge",
            "fact_key": "test_fact",
            "fact_value": "test value",
            "embedding": [0.1, 0.2, 0.3, 0.4, 0.5],
        }
        fact = repo.create(fact_data)
        
        assert fact is not None
        assert fact.id is not None
        assert fact.embedding is not None
        assert len(fact.embedding) == 5

    def test_memory_summary_with_embedding(self, pgvector_db):
        from llm_rpg.storage.repositories import MemorySummaryRepository
        from llm_rpg.storage.models import SessionModel, UserModel, WorldModel
        
        db = pgvector_db
        
        world = WorldModel(code="test_world2", name="Test World 2")
        db.add(world)
        db.commit()
        
        user = UserModel(username=f"test2_{uuid.uuid4().hex[:8]}", email="test2@test.com")
        db.add(user)
        db.commit()
        
        session = SessionModel(user_id=user.id, world_id=world.id)
        db.add(session)
        db.commit()
        
        repo = MemorySummaryRepository(db)
        summary_data = {
            "session_id": session.id,
            "scope_type": "session",
            "summary_text": "Test summary",
            "embedding": [0.5, 0.4, 0.3, 0.2, 0.1],
        }
        summary = repo.create(summary_data)
        
        assert summary is not None
        assert summary.id is not None
        assert summary.embedding is not None

    def test_embedding_json_storage(self, pgvector_db):
        from llm_rpg.storage.repositories import MemoryFactRepository
        from llm_rpg.storage.models import SessionModel, UserModel, WorldModel
        
        db = pgvector_db
        
        world = WorldModel(code="test_world3", name="Test World 3")
        db.add(world)
        db.commit()
        
        user = UserModel(username=f"test3_{uuid.uuid4().hex[:8]}", email="test3@test.com")
        db.add(user)
        db.commit()
        
        session = SessionModel(user_id=user.id, world_id=world.id)
        db.add(session)
        db.commit()
        
        repo = MemoryFactRepository(db)
        large_embedding = [float(i) / 100.0 for i in range(384)]
        
        fact_data = {
            "session_id": session.id,
            "fact_type": "large_embedding_test",
            "fact_key": "large_fact",
            "fact_value": "large value",
            "embedding": large_embedding,
        }
        fact = repo.create(fact_data)
        
        fetched = repo.get_by_id(fact.id)
        assert fetched is not None
        assert fetched.embedding is not None
        assert len(fetched.embedding) == 384


@pytest.mark.pgvector
class TestPgvectorWithSQLAlchemy:
    def test_sqlalchemy_vector_column(self, postgres_skip):
        from sqlalchemy import create_engine, Column, String, JSON
        from sqlalchemy.orm import declarative_base, Session
        from sqlalchemy.dialects.postgresql import ARRAY, FLOAT
        
        engine = create_engine(postgres_skip)
        Base = declarative_base()
        
        class TestEmbedding(Base):
            __tablename__ = "test_sqlalchemy_embeddings"
            id = Column(String, primary_key=True)
            text = Column(String)
            embedding = Column(JSON)
        
        Base.metadata.create_all(engine)
        
        with Session(engine) as session:
            test_emb = TestEmbedding(
                id=str(uuid.uuid4()),
                text="test text",
                embedding=[0.1, 0.2, 0.3, 0.4, 0.5]
            )
            session.add(test_emb)
            session.commit()
            
            fetched = session.query(TestEmbedding).first()
            assert fetched is not None
            assert fetched.embedding is not None
            assert len(fetched.embedding) == 5

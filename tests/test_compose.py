from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_compose() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def test_no_version_key():
    assert "version" not in load_compose()


def test_langfuse_has_its_own_database():
    compose = load_compose()
    url = compose["services"]["langfuse"]["environment"]["DATABASE_URL"]
    assert url.rsplit("/", 1)[-1] == "langfuse"
    assert compose["services"]["postgres"]["environment"]["POSTGRES_DB"] == "solar_assistant"
    init_sql = (ROOT / "db" / "init.sql").read_text(encoding="utf-8")
    assert "CREATE DATABASE langfuse" in init_sql


def test_postgres_image_and_healthcheck():
    postgres = load_compose()["services"]["postgres"]
    assert postgres["image"].startswith("pgvector/pgvector:pg17")
    assert "pg_isready -h 127.0.0.1" in " ".join(postgres["healthcheck"]["test"])
    mounts = " ".join(postgres["volumes"])
    assert "db/init.sql:/docker-entrypoint-initdb.d/01_init.sql" in mounts
    assert "db/schema.sql:/docker-entrypoint-initdb.d/02_schema.sql" in mounts


def test_schema_sql_names_no_schema():
    schema = (ROOT / "db" / "schema.sql").read_text(encoding="utf-8").lower()
    assert "public." not in schema

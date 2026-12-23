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


def test_published_ports_bind_to_localhost_only():
    # "5432:5432" listens on every interface, so anyone on the same Wi-Fi could connect.
    for name, service in load_compose()["services"].items():
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name} publishes {port} beyond localhost"


def test_langfuse_secrets_have_no_default():
    env = load_compose()["services"]["langfuse"]["environment"]
    for key in ("NEXTAUTH_SECRET", "SALT"):
        value = env[key]
        assert ":?" in value, f"{key} must fail when unset, not fall back to a default: {value}"
        assert "change-me" not in value
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "change-me" not in example

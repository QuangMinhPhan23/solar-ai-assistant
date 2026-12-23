-- Runs once, on an empty volume, as 01_init.sql.
-- Langfuse gets its own database so tracing never shares tables with application data.
CREATE DATABASE langfuse;

-- pgvector for the solar_assistant database (the one POSTGRES_DB created).
CREATE EXTENSION IF NOT EXISTS vector;

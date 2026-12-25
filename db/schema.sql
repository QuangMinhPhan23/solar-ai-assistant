-- Application schema. Runs once on an empty volume as 02_schema.sql, after init.sql.
-- Tests apply this same file inside a throwaway schema, so nothing here names a schema:
-- every object lands in the first schema on the search_path.

-- Raw readings, exactly as in the DKASC CSV. No cleaning happens on load:
-- each metric tool applies its own filter at query time.
-- Timestamps are local site time (Yulara, UTC+09:30) without a zone, as in the source file.
CREATE TABLE IF NOT EXISTS solar_readings (
    id                                bigserial PRIMARY KEY,
    ts                                timestamp without time zone NOT NULL,
    current_phase_average_mean        double precision,  -- A
    active_energy_delivered_received  double precision,  -- cumulative meter, kWh, rolls over at 10,000,000
    active_power                      double precision,  -- kW, AC
    wind_speed                        double precision,  -- m/s
    weather_temperature_celsius       double precision,  -- ambient, degrees C
    global_horizontal_radiation       double precision,  -- GHI, W/m2 (99999.9 is a sentinel)
    wind_direction                    double precision,  -- degrees
    weather_daily_rainfall            double precision,  -- mm
    max_wind_speed                    double precision,  -- m/s
    air_pressure                      double precision,  -- hPa
    hail_accumulation                 double precision,
    pyranometer_1                     double precision,  -- plane-of-array irradiance, W/m2
    temperature_probe_1               double precision,  -- module temperature, degrees C
    temperature_probe_2               double precision   -- module temperature, degrees C
);

CREATE INDEX IF NOT EXISTS solar_readings_ts_idx ON solar_readings (ts);

-- Document chunks for retrieval. embedding is BAAI/bge-small-en-v1.5 (fastembed, local), 384
-- dimensions; app/config.py embedding_dimensions must match.
CREATE TABLE IF NOT EXISTS document_chunks (
    id           bigserial PRIMARY KEY,
    source       text NOT NULL,
    chunk_index  integer NOT NULL,
    content      text NOT NULL,
    embedding    vector(384) NOT NULL,
    content_tsv  tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    UNIQUE (source, chunk_index)
);

CREATE INDEX IF NOT EXISTS document_chunks_embedding_idx
    ON document_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS document_chunks_tsv_idx
    ON document_chunks USING gin (content_tsv);

-- Hybrid search: a semantic ranking (cosine distance) and a keyword ranking (full text),
-- fused with Reciprocal Rank Fusion: score = sum over rankings of 1 / (rrf_k + rank).
-- The keyword query comes from websearch_to_tsquery with its AND operators turned into OR,
-- so a full-sentence question still matches chunks that contain only some of its words.
CREATE OR REPLACE FUNCTION hybrid_search(
    query_text       text,
    query_embedding  vector(384),
    match_count      integer,
    rrf_k            integer DEFAULT 60
)
RETURNS TABLE (
    chunk_id       bigint,
    chunk_source   text,
    chunk_content  text,
    rrf_score      double precision,
    semantic_rank  bigint,
    keyword_rank   bigint
)
LANGUAGE sql STABLE
AS $$
    WITH semantic AS (
        SELECT dc.id,
               row_number() OVER (ORDER BY dc.embedding <=> query_embedding) AS rank_no
        FROM document_chunks dc
        ORDER BY dc.embedding <=> query_embedding
        LIMIT match_count * 2
    ),
    kw_query AS (
        SELECT replace(websearch_to_tsquery('english', query_text)::text, ' & ', ' | ')::tsquery AS q
    ),
    keyword AS (
        SELECT dc.id,
               row_number() OVER (ORDER BY ts_rank_cd(dc.content_tsv, kq.q) DESC, dc.id) AS rank_no
        FROM document_chunks dc, kw_query kq
        WHERE dc.content_tsv @@ kq.q
        ORDER BY ts_rank_cd(dc.content_tsv, kq.q) DESC, dc.id
        LIMIT match_count * 2
    )
    SELECT dc.id,
           dc.source,
           dc.content,
           coalesce(1.0 / (rrf_k + s.rank_no), 0.0)
             + coalesce(1.0 / (rrf_k + k.rank_no), 0.0) AS rrf_score,
           s.rank_no,
           k.rank_no
    FROM semantic s
    FULL OUTER JOIN keyword k ON s.id = k.id
    JOIN document_chunks dc ON dc.id = coalesce(s.id, k.id)
    ORDER BY rrf_score DESC, dc.id
    LIMIT match_count;
$$;

-- Questions asked on the web demo per day (UTC), so the daily limit survives restarts.
CREATE TABLE IF NOT EXISTS demo_usage (
    day        date PRIMARY KEY,
    questions  integer NOT NULL
);

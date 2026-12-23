---
paths: ["app/tools/**", "db/**", "app/retrieval/**", "app/load_data.py", "app/database.py"]
---

# SQL rules

- Every value is a query parameter: `%(start)s`, never an f-string or `%` formatting. Ruff S608 checks this.
- A varying identifier (schema name) goes through `psycopg.sql.Identifier`, never string concatenation.
- Aggregation units come from the whitelist in `app/tools/common.py` and are passed to `date_trunc` as a parameter.
- Date ranges are `ts >= start AND ts < end + 1 day`, so the last day is fully included.
- Metric queries read through `DEDUPED_READINGS_CTE` so a duplicate timestamp is never counted twice.
- Round in Python: Postgres has no `round(double precision, integer)`.
- Constants (DC capacity, temperature coefficient, G_ref, interval hours) come from `Settings` and go in as
  parameters, once.
- `db/schema.sql` must not name a schema: tests apply it inside a throwaway schema.

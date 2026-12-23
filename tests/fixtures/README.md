# mini_readings.csv

Hand-built fixture for the `db` tests. Every expected value in `tests/test_tools_db.py` is worked
out by hand from these rows. Planted problems:

| Row (time on 2024-03-10 unless stated) | Planted problem |
|---|---|
| 2023-12-31 12:00 | Outside the question scope: dropped by the default load |
| 00:00 | Negative power (-0.2 kW), night |
| 06:00 | Night generation: 2 kW with POA 5 W/m2 |
| 10:05 (first) | GHI sentinel 99999.9 |
| 10:05 (second) | Duplicate timestamp with a different power (700 kW): must not be counted |
| 10:10, 10:15 | Gap: missing rows |
| 10:20 | Nulls: power, meter, ambient, GHI |
| 12:00 | POA 2,000 W/m2: above the physical limit, excluded from PR, kept in energy |
| 2024-03-11 12:00 | Module temperature null: excluded from PR. Meter rolled over before 12:00 on 03-10 |

Meter readings (deduplicated, non-null): 9,999,800 / 9,999,800.5 / 9,999,900 / 9,999,950 / 50 / 150,
so the meter delta with the 10,000,000 rollover added back is 0.5 + 99.5 + 50 + 100 + 100 = 350 kWh.

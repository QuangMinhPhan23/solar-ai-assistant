# Desert Gardens PV system: overview, data and metric definitions

## System specifications

The Desert Gardens system is Site 1 of the DKASC Yulara Solar Centre, a distributed 1.8 MW solar PV plant at Yulara, near Uluru (Ayers Rock), Northern Territory, Central Australia. Location: latitude -25.24, longitude 130.98.

- DC capacity (P_STC, installed peak power): 1,058.4 kWp
- Module technology: polycrystalline silicon (poly-Si)
- Mounting: fixed-tilt ground mount
- Commissioned: 2016
- Temperature coefficient of power (gamma): -0.004 per degree C (-0.4 %/degree C), typical for poly-Si
- Reference irradiance (G_ref): 1,000 W/m2, standard test conditions at 25 degrees C cell temperature

## Dataset

Source: DKASC (Desert Knowledge Australia Solar Centre), file 5-Site_DG-PV1-DB-DG-M1A.csv, with 966,785 rows from April 2016. Readings are logged every 5 minutes. Timestamps are local site time (ACST, UTC+09:30) without a time zone; plane-of-array irradiance peaks between 12:00 and 13:00.

The question scope is 2024-01-01 to 2025-08-31. That scope holds 164,484 rows. The last reading is 2025-08-23 00:55, so August 2025 is incomplete and the latest complete month is July 2025.

## Column meanings

- timestamp: time of the reading, local site time.
- Active_Power: instantaneous AC power output of the system, kW.
- Active_Energy_Delivered_Received: cumulative net energy meter since commissioning, kWh. It rolls over to zero at 10,000,000 kWh; this happened on 2025-06-18.
- Current_Phase_Average_Mean: average phase current, A.
- Pyranometer_1: plane-of-array irradiance (POA), the irradiance on the module surface, W/m2.
- Global_Horizontal_Radiation: global horizontal irradiance (GHI), direct plus diffuse on a horizontal plane, W/m2.
- Temperature_Probe_1 and Temperature_Probe_2: module (back-of-panel) temperature sensors, degrees C.
- Weather_Temperature_Celsius: ambient air temperature, degrees C.
- Wind_Speed, Max_Wind_Speed (m/s), Wind_Direction (degrees), Air_Pressure (hPa), Weather_Daily_Rainfall (mm), Hail_Accumulation.

## Data caveats in the question scope

- Gaps: 326 gaps with 8,328 missing 5-minute intervals; the longest is about 3 days. 592 of 609 days have data. Summing power therefore undercounts energy, by about 10% over the scope and 29% in August 2024.
- Meter cross-check: the cumulative meter rises by about 1,479,324 kWh over the scope, against about 1,336,580 kWh from summed power. The meter keeps counting through logger gaps.
- Nulls: weather and irradiance columns are empty on about 11% of rows, power on about 6%. Empty fields are stored as NULL.
- GHI sentinel: Global_Horizontal_Radiation is stuck at 99999.9 for 13,524 rows, mostly in July and August 2025. A further 1,126 rows read above 1,500 W/m2 (median about 2,584 W/m2) in March and April 2024, a sensor drift. GHI is therefore never used to filter energy or PR.
- POA sentinel: Pyranometer_1 reads 99999.9 once (2024-04-02 12:55). Otherwise POA is reliable and is the irradiance used for PR.
- Negative power: 77,486 rows (47%) are small night-time draws, down to about -0.35 kW. Excluding them changes energy by under 0.1%.
- Twilight output: 2,261 rows have power above 0 with POA below 10 W/m2, about 748 kWh in total. These are mostly real dawn and dusk output and stay in the energy total.
- Module probe: Temperature_Probe_1 reads a median 17.5 degrees C above ambient at night (minimum 30.2 degrees C), so it is a module temperature with an offset rather than a true cell temperature. It is used as T_cell by day.
- Peak power: 832.9 kW on 2024-02-01 at 12:50, 78.7% of DC capacity. Only 16 rows exceed 800 kW and there is no clear clipping plateau.
- Duplicate timestamps: none in the file.

## Metric definitions

Energy (kWh): the sum of 5-minute AC power readings times 5/60 hours, over rows where power is present and not negative. Results include coverage (intervals with a power reading against intervals in the calendar period) and the meter delta for the same period.

Specific yield (kWh/kWp): energy divided by the DC capacity of 1,058.4 kWp. Also called final yield or equivalent full-load hours.

Temperature-corrected performance ratio (PR, %): PR_temp = sum(P_AC * dt) / sum(P_STC * G_POA / G_ref * dt * (1 + gamma * (T_cell - 25))) * 100. Numerator and denominator use the same rows: power not negative, POA between 10 and 1,500 W/m2, module temperature present. On this site PR is about 54% in January 2024, 23% to 67% by month and about 42% over the scope. That level is genuine: midday power dips suggest curtailment, and the plant output is far below what the irradiance would allow.

Sunshine hours: 5-minute intervals with irradiance of at least 120 W/m2, times 5/60 hours. GHI is used where valid, POA where GHI is missing or a sentinel. The WMO threshold is defined on direct beam irradiance, so this is an approximation.

Mean daily production (kWh/day): energy divided by the number of days that have at least one power reading.

## Cleaning decisions

The raw readings are stored untouched. Each metric applies its own filter at query time, because one shared filter (every column valid, irradiance between 10 and 1,500 W/m2) keeps only 35.7% of rows, loses 23% of the energy and leaves no rows at all for August 2025.

The spec's night-generation rule (irradiance below 10 W/m2 and power above 5% of minimum daytime production) is degenerate on this data, since the minimum daytime power is about 0.26 kW. All output with POA below 10 W/m2 is reported as night generation in the data quality report and kept in the energy total.

Duplicate timestamps, if any, are counted once in every metric and reported by the data quality check.

## Clipping

Clipping loss detection (inverter AC limit) is planned for a later round. The data shows no clear plateau: peak output is 78.7% of DC capacity, which is itself the likely finding.

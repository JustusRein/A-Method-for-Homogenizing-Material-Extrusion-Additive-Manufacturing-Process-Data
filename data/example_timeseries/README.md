# Example time-series data (synthetic)

These two files are **synthetic** and only demonstrate the time-series homogenization
(paper, section 6.4, second verification use case). They mimic the telemetry of two
different machines with different column names and sampling rates:

| file | machine | source naming | sampling |
|---|---|---|---|
| `mk4-01_telemetry.csv` | Prusa MK4 | PrusaLink (`temp_nozzle`, `temp_bed`, `axis_x`, ...) | 0.5 s |
| `a1-01_telemetry.csv`  | Bambu Lab A1 | MQTT report (`nozzle_temper`, `bed_temper`, `spd_mag`, ...) | 2 s |

After ingestion both are stored as unified CSV files with harmonized labels
(`sensor.nozzle_temperature`, ...), consistent units and a common 1 s time step
(`MEXDATA_TIMESERIES_STEP_S`). Unmapped columns (e.g. `mc_percent`) are kept as `unmapped.*`.

# Codebase audit and stabilization

The October 29, 2026 audit is a historical record. The full findings, test
results, and dependency audit are preserved in Git at commit `e3d8de0`.
For current setup, validation commands, and deployment behavior, see the
[README](README.md).

The audit led to regression tests and fixes for three issues:

- Token cleanup delegated timestamp comparisons to the database to handle
  SQLite records loaded without timezone information.
- Token cleanup accepted both numeric JWT clock leeway and `timedelta` values.
- Registration and login treated JSON that exceeds the decoder's nesting
  limit as invalid input.

It also updated PyJWT and Werkzeug and added branch coverage with an 85%
minimum. The recorded dependency audit applies to the lockfile at that time.
Use the [current audit command](README.md#tests-and-maintenance) to check
today's lockfile.

Since the audit, GitHub Actions has been added for SQLite and PostgreSQL.
The dependency refresh in `8e5b39c` also verified a Docker build and confirmed
that the container could start and serve the health endpoint with PostgreSQL.
The audit's original CI and Docker validation follow-ups are complete.

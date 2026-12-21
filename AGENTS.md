# Project Instructions

This repository is the HTTP API for the Translate PDF SDK (`translate_pdf`). The SDK does the processing. The API adds
users, private files, encrypted LLM credentials, queued runs and their progress.

## General files

- Never modify the README unless asked
- Never suppress or bypass SonarQube, linting, formatting, or type-checking rules (`NOSONAR`, `noqa`, `type: ignore`, `pylint: disable`, etc.).
- Never modify quality configurations, exclusions, or rule severity to circumvent violations.
- Fix the root cause instead of masking errors or weakening type safety.

## Contract

- `openapi/openapi.yaml` is the source of truth. Change it first, then the code.
- Never add or change an endpoint, field, status code or error code that the contract does not describe.
- Give every request string and list a minimum and maximum length, and every number a range, in the contract, in the
  HTTP schemas and in the database.
- `scripts/check_contract.py` checks that the API matches the contract and that the contract gives every limit. It does
  not check the database.

## Architecture

- Follow the hexagonal layout under `src/translate_pdf_api/`:
  - `domain/`: entities, value objects and their rules. Import only the standard library and other domain modules.
  - `application/`: use cases, and the ports they need in `ports.py`. Import only the domain.
  - `adapters/inbound/http/`: FastAPI routers and request/response schemas.
  - `adapters/inbound/worker/`: the loop that claims and executes runs.
  - `adapters/outbound/<system>/`: implementations of ports, such as `postgres`, `rabbitmq`, `translate_pdf` and `crypto`.
  - `config.py`: every environment setting. No other module reads the environment.
  - `main.py`: the only place that creates adapters and passes them to use cases.
- Add a port only for something outside the process, such as the database, the SDK or encryption.
- Keep FastAPI, Pydantic, psycopg2 and SDK types out of `domain/` and `application/`.
- Do not add Redis, Valkey, an ORM, or more services without a concrete requirement.

## Runs and events

- PostgreSQL is the record of runs and events. RabbitMQ only delivers jobs to workers and events to connected clients.
- Save first, then publish: write a run's state change and its event in one transaction, and let the relay send it.
- Messages may arrive twice or out of order. Claim a run in PostgreSQL before working on it, check the attempt number on
  every write, and order events by `sequence`.
- Clients follow runs over server-sent events. Do not make them poll.

## SDK

- Import `translate_pdf` only in `adapters/outbound/translate_pdf/`, and only from `translate_pdf.sdk.v1`. The one
  exception is the child process that checks uploads: it imports the SDK's validation module alone, because loading the
  whole SDK takes seconds.
- Do not reimplement processing that the SDK already does. If something is missing, propose a change to the SDK.
- Always set the SDK's layout model. Otherwise it falls back to a local Ollama model.
- Give the SDK a fixed file name, so users' file names never reach its shared tables.
- Keep settings that a run does not use at fixed values, so they cause no cache misses.
- Always follow the SDK's `main` branch, which holds its latest release. Never write an SDK version or commit by hand.
- `uv sync --upgrade-package translate-pdf` moves to the latest `main`. If its SQL scripts changed, copy them as well.

## Ownership and cache

- Files, runs, events, results, credentials and settings are private to one user. Every use case receives the current
  user, and every query on these tables filters by that user.
- Answer 404 for another user's resource, exactly as for one that does not exist.
- The SDK's cache is separate for each user. Always set its `cache_scope` to the user of the run.
- Uploaded PDFs with the same content are stored once for all users. Never expose or accept SDK IDs, cache keys or
  content hashes, and never tell a user that someone else already stored the same content.

## Security

- Never trust incoming data. Validate it at the HTTP boundary, and keep the business rules in the domain.
- Treat PDFs as malicious: enforce the size limit while reading, and parse them only in a resource-limited child process.
- Encrypt LLM keys before storing them. Never return, log or store one in plain text, in a run or in an event.
- Pass keys to a child process through a pipe, never through arguments or its environment.
- Check custom LLM base URLs when they are saved and again before every run. Never follow their redirects.
- TLS verification may be turned off only on a credential that has a custom base URL, never globally.
- Use query parameters for every SQL value.
- Never put document text, file names, emails, credentials or raw provider errors in logs, messages, events or API errors.

## Database SQL

- `database/sdk/` holds read-only copies of the SDK's scripts. Change them in the SDK, and copy `00_init.sql`,
  `01_schema.sql` and `03_data.sql` from its `database/` folder on `main` once they are released.
- `database/10_api_schema.sql` creates everything the API owns, in the `api` schema. Never alter the SDK's tables.
- Treat these scripts as fresh-database bootstrap files executed in filename order by PostgreSQL Compose initialization;
  they do not upgrade existing databases. Do not add numbered migration files.
- Give every table, column and index a concrete use. Enforce invariants with constraints where the database can.

## Python

- Use Python 3.14 and the `src/` layout.
- Do not add argparse arguments. Settings come from the environment through `config.py`.
- Keep `translate_pdf_api.main:main` as the API entry point and `translate_pdf_api.main:run_worker` as the worker's.
- Keep each class in its own file unless the classes are tightly related. For example, `RunStatus` may live alongside
  `Run`, but unrelated classes must have separate files.
- Never use `Any`. Use concrete types, `TypedDict`, `Protocol`, or another explicit type.
- Preserve the existing behavior and user changes unless the task explicitly requires a change.

## Logging

- Use the standard library `logging` API.
- The worker's log includes the SDK's own log lines. Never forward the raw output of a child process or the logs of other
  libraries: they may quote documents or providers.
- Put values that must be visible in the console directly in the message using lazy `%s` placeholders; do not rely on
  `extra` for human-readable log details.

## Tests

- Tests should only be created when asked, never write a test for a new file or existing file unless we specified that
  we wanted to create a test
- Tests should mimic the original code scaffolding

## Required Checks

Run these commands at the end of every coding task, after all edits are complete:

```bash
uv run mypy src
uv run ruff check .
uv run python scripts/check_contract.py
```

Fix all reported errors before considering the task complete. If a command is unavailable,
report that clearly instead of skipping the check silently.

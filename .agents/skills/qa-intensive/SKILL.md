---
name: qa-intensive
description: Merciless QA of this API. Writes exhaustive, hostile Bruno request folders for every endpoint, runs them against a throwaway stack, reports the bugs, then holds the code with pytest at 100% line and branch coverage, a test for every module and model, and proof that the tests notice breakage. Use whenever the user asks to QA, stress, break, attack, or "be an asshole to" the API or an endpoint, to test a new or changed endpoint, to add tests or raise coverage, or to check a feature before merging or releasing it, even if they don't name Bruno or pytest.
---

# QA intensive run

The aim is to find what is wrong, not to confirm that things work. Run the whole flow for
"QA this". For a narrower request, run the parts it needs: a new endpoint needs its Bruno
folder, its tests and the checks, not the other 29 folders.

## Rules

- **The user's data is not test data.** Never point the suite at the user's running stack or
  remove its volumes: it creates accounts, and glossary entries that can't be deleted. Use
  `qa/run.sh` or `qa/tools/stack.sh`, and remove only what you started.
- **Nothing is billed.** LLM credentials point at `https://example.com/v1` with a fake key.
- **The contract decides what is right**, with `AGENTS.md`, not what the code does today. A
  request that fails because the API is wrong stays failing. Changing its expectation hides
  the bug.
- **Report first.** Fix findings only when asked.
- **No suppressions** to get any check green.

## 1. Map what can be attacked

Read `AGENTS.md`, `openapi/openapi.yaml`, the routers, the domain rules, the constraints in
`database/10_api_schema.sql` and the existing Bruno collection
(`qa/` in the repo). List every endpoint, every
limit, every state a resource can be in and every promise `AGENTS.md` makes.

## 2. Write the Bruno folders

One folder per endpoint, `T0001 - Register`, with requests `T0001-01 Valid account (201)`,
plus folders that cross endpoints (protocol abuse, another user's resources). Each folder
registers its own user and deletes it at the end, so it runs alone and in any order.
`scripts/bruno_folders.py` writes folders in this shape and adds the checks every response
must pass: never 500, private headers, and errors with exactly the contract's fields. Keep
new numbers after the existing ones.

Attack each endpoint with:

- **Every limit:** exactly at it, one over, one under, empty, only spaces or no-break spaces,
  NUL, newline, invisible and right-to-left characters, wrong types, `null`, unknown fields.
- **Authentication:** none, garbage, expired, signed out, another scheme. A bad request
  without a token must still answer 401.
- **Ownership:** another user's id answers exactly like one that does not exist, also when
  you are at a limit, when it is finished or busy, and in lists and pages.
- **Races:** send the same request many times at once (`bru.sendRequest` with
  `Promise.all`): sign-in lockout, duplicate creation, limits, quota, update against delete.
  This is where the worst bugs were.
- **Hostile files:** broken, encrypted, huge, scripted and fake PDFs from
  `fixtures/make_fixtures.py`.
- **Addresses:** private and loopback hosts in every spelling, IPv4 inside IPv6, redirects.
- **Protocol:** oversized bodies and headers, wrong content type, broken JSON, path tricks,
  wrong methods.
- **Secrets:** no key, password, hash, file content or SDK id in any response or log.

Bruno pitfalls that look like API bugs:

- It rewrites a raw body whose content type contains lowercase `json`. Label raw bodies
  `application/JSON`.
- The web server may refuse an oversized header itself, with a plain 400.
- Keep `followRedirects: false` and `encodeUrl: false`, or Bruno repairs the attack.

## 3. Run them

```bash
qa/run.sh
```

It starts the throwaway stack from `qa/tools/` (port 3100, settings from `qa.env`, never the
user's `.env`), rebuilds the PDFs with `fixtures/make_fixtures.py`, runs `T0002` alone first
because the sign-in lockout measures time, then every other folder. Then it restarts the
`api` service for the requests that need another setting, checks the server logs for
tracebacks and removes the stack and the PDFs: never commit a PDF. Reports are in
`qa/results/`. It exits 1 when anything failed. A full run is slow: run it in the
background. `QA_KEEP=1` leaves the stack and the PDFs in place.

To run some folders by hand against a running stack, use the `QA` environment:

```bash
cd qa && bru run "T0012 - Upload file" -r --env QA --reporter-json results/x.json
python3 tools/summary.py results/x.json
```

The requests that need another server setting skip unless their variable is passed:

| Server setting | Variable for `bru` |
|---|---|
| `MAX_USER_STORAGE_MIB=1` | `small_quota=true` |
| `SIGNUP_ENABLED=false` | `signup_disabled=true` |

A new request of that kind needs its own step in `qa/run.sh`.

Also read the `api` and `worker` logs for tracebacks. For each failure decide: API bug,
contract gap, or mistake in the request. Fix your own mistakes and run those folders again.

## 4. Report

Lead with the bugs in a table (severity, what happens, where), reproduced, not guessed. Then
behavior that is allowed but worth a decision, then what was not tested and why. The shared
glossary is shared on purpose.

## 5. Hold it with tests

Needs the test servers:

```bash
docker compose -p translate-pdf-api-tests --env-file tests/test.env up -d --wait postgres rabbitmq
uv run pytest --cov
docker compose -p translate-pdf-api-tests --env-file tests/test.env down --volumes
```

- `tests/` mirrors the source tree, and **every** module has a test file, also ones that only
  hold models. `tests/test_scaffolding.py` enforces it.
- Pin every shape, so that a change to it has to be made twice: fields and types of models
  (`ModelTestCase`), HTTP schemas and their limits (`SchemaTestCase`), ports, enum values,
  settings and their defaults, and the database's columns, constraints and grants.
- `unittest` classes with `self.assert*`, because ruff refuses bare `assert`. pytest runs them.
- Test adapters against the real PostgreSQL and RabbitMQ; use helpers in `tests/support/`.
- Generate dummy passwords with `secrets`, so none is written in the code.
- Every bug found above gets a test that fails without its fix.

## 6. Prove that the tests notice

100% coverage only says that the lines ran. The first time, it hid ten user filters that
could be deleted with every test still passing.

```bash
uv run --env-file tests/test.env python .agents/skills/qa-intensive/scripts/remove_user_filters.py
```

One is expected to stay: the list of contents in `delete_user` only narrows a delete that
already skips contents in use. Any other needs a test with a second user's data beside the
first's.

Then break a few things in a copy of the project and expect failures: add a field to a model
and to a response, loosen a limit, add a method to a port, change a default, drop the attempt
check of a run. Cover whatever the change at hand could get wrong.

## 7. Check and clean up

```bash
uv run mypy src
uv run ruff check .
uv run python scripts/check_contract.py
MYPYPATH=src uv run mypy src tests
qa/tools/stack.sh down --volumes  # only after QA_KEEP=1
docker image rm translate-pdf-api:qa
```

# Translate PDF API

> [ ! ] Under construction this is AI generated i will change ASAP [ ! ] 

## QA

`qa/` is a [Bruno](https://www.usebruno.com/) collection that attacks every endpoint: limits,
authentication, other users' resources, races, hostile PDFs, private addresses and protocol
abuse. Run it before every release:

```bash
qa/run.sh
```

It needs Docker, [uv](https://docs.astral.sh/uv/) and the Bruno CLI
(`npm install -g @usebruno/cli`, or set `BRU` to its path). The script:

1. Builds the API image and starts a throwaway stack on port 3100, with the settings of
   `qa/tools/qa.env`. It never reads your `.env` or touches your own stack.
2. Builds the test PDFs with `qa/fixtures/make_fixtures.py`. No PDF is kept in the repo.
3. Runs `T0002 - Sign in` alone, because its lockout requests measure time, then every
   other `T0*` folder.
4. Restarts the API with `MAX_USER_STORAGE_MIB=1` and then `SIGNUP_ENABLED=false`, and runs
   the requests that need those settings.
5. Checks the API and worker logs for tracebacks.
6. Deletes the stack, its volumes, its image and the PDFs.

It prints the failed requests and exits with 1 when anything failed. The reports are in
`qa/results/`. To look into a failure, keep the stack and the PDFs with `QA_KEEP=1 qa/run.sh`,
run single folders against it, and remove it afterwards:

```bash
cd qa
bru run "T0012 - Upload file" -r --env QA --reporter-json results/upload.json
python3 tools/summary.py results/upload.json
cd .. && qa/tools/stack.sh down --volumes && rm -f qa/fixtures/*.pdf
```

Each `T0*` folder registers its own user and deletes it at the end, so folders run alone
and in any order. Every response must also pass the folder checks: never a 500, private
headers, and errors with exactly the fields of `openapi/openapi.yaml`.

`Happy path` is a manual walk-through of a real translation, not part of the run. Build the
PDFs, select the `Local` environment, fill in `llm_api_key` and run the folder. The LLM
provider receives the PDF and may charge for it.

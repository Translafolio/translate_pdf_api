"""Write QA folders into a Bruno opencollection.

    from bruno_folders import Folder

    folder = Folder(30, "Exports", "`GET /exports`.")
    folder.account()
    folder.add("Own export", "GET", "/exports", status=200)
    folder.add("No token", "GET", "/exports", status=401, code="unauthenticated", auth=None)
    folder.teardown()

Run it with PYTHONPATH set to this folder. QA_COLLECTION chooses the collection. A folder
that already exists is never replaced, as it may hold edits made by hand.
"""

import json
import os
from pathlib import Path

ROOT = Path(
    os.environ.get("QA_COLLECTION", Path(__file__).resolve().parents[4] / "qa")
).expanduser()

FOLDER_TESTS = r"""const status = res.getStatus();
test("never 500", () => expect(status, "a 500 is always a bug").to.not.equal(500));
if (!req.getHeader("X-QA-Raw")) {
  test("private response headers", () => {
    expect(res.getHeader("cache-control")).to.equal("no-store");
    expect(res.getHeader("x-content-type-options")).to.equal("nosniff");
    expect(res.getHeader("server")).to.be.undefined;
  });
  if (status >= 400) {
    test("errors are problem+json with exactly the contract's fields", () => {
      expect(res.getHeader("content-type")).to.contain("application/problem+json");
      expect(Object.keys(res.getBody()).sort()).to.eql(["code", "errors", "status", "title"]);
      expect(res.getBody().status).to.equal(status);
    });
  }
}"""

# Helpers for scripts that send their own requests (races, polling, streams).
CALL = r"""const base = bru.getEnvVar("base_url");
const call = async (method, path, o = {}) => {
  const headers = { ...(o.headers || {}) };
  if (o.token) headers.authorization = "Bearer " + o.token;
  if (o.json !== undefined) headers["content-type"] = "application/json";
  const data = o.json !== undefined ? JSON.stringify(o.json) : o.data;
  try {
    const r = await bru.sendRequest({ method, url: base + path, headers, data, timeout: o.timeout || 30000 });
    return { status: r.status, body: r.data };
  } catch (e) {
    return { status: e.status || 0 };
  }
};
const count = (list, status) => list.filter((r) => r.status === status).length;
"""

# A tiny valid one-page PDF. A different label gives different bytes.
MAKE_PDF = r"""const makePdf = (label) => {
  const objs = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
    "<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>", "<</Title(" + label + ")>>"];
  let out = "%PDF-1.7\n";
  const offsets = [];
  objs.forEach((o, i) => { offsets.push(out.length); out += (i + 1) + " 0 obj\n" + o + "\nendobj\n"; });
  const xref = out.length;
  out += "xref\n0 " + (objs.length + 1) + "\n0000000000 65535 f \n";
  offsets.forEach((o) => { out += String(o).padStart(10, "0") + " 00000 n \n"; });
  out += "trailer\n<</Size " + (objs.length + 1) + "/Root 1 0 R/Info 4 0 R>>\nstartxref\n" + xref + "\n%%EOF\n";
  return out;
};
const unique = () => "qa" + Date.now() + Math.floor(Math.random() * 1e6);
"""


def scalar(value: str, indent: int) -> str:
    if "\n" in value:
        pad = " " * indent
        lines = "\n".join(pad + line if line else "" for line in value.split("\n"))
        return "|-\n" + lines
    return json.dumps(value)


class Folder:
    def __init__(self, number: int, title: str, docs: str) -> None:
        self.code = f"T{number:04d}"
        self.name = f"{self.code} - {title}"
        self.path = ROOT / self.name
        self.path.mkdir()
        self.seq = 0
        folder = [
            "info:",
            f"  name: {json.dumps(self.name)}",
            "  type: folder",
            f"  seq: {number + 1}",
            "",
            "request:",
            "  auth: inherit",
            "  scripts:",
            "    - type: tests",
            f"      code: {scalar(FOLDER_TESTS, 8)}",
            "",
            f"docs: {scalar(docs, 2)}",
            "",
        ]
        (self.path / "folder.yml").write_text("\n".join(folder))

    def add(
        self,
        title: str,
        method: str,
        url: str,
        *,
        status: int | str | None = None,
        code: str | None = None,
        body: object = None,
        raw: str | None = None,
        file: str | None = None,
        content_type: str | None = None,
        headers: dict[str, str] | None = None,
        auth: str | None = "inherit",
        before: str | None = None,
        after: str | None = None,
        tests: str | None = None,
        docs: str | None = None,
        label: str | None = None,
        timeout: int = 60000,
    ) -> None:
        self.seq += 1
        number = label or f"{self.seq:02d}"
        suffix = f" ({status})" if isinstance(status, int) else ""
        name = f"{self.code}-{number} {title}{suffix}"
        if "/" in name:
            raise ValueError(name)
        headers = dict(headers or {})
        kind = data = None
        if body is not None:
            kind, data = "json", json.dumps(body, indent=2, ensure_ascii=False)
        elif raw is not None:
            kind, data = "text", raw
            # Upper case on purpose: Bruno rewrites bodies it sees as "json"; the server does not care.
            headers.setdefault("Content-Type", content_type or "application/JSON")
        elif file is not None:
            kind = "file"
        if content_type and kind != "text":
            headers["Content-Type"] = content_type

        out = ["info:", f"  name: {json.dumps(name, ensure_ascii=False)}", "  type: http", f"  seq: {self.seq}", ""]
        out += ["http:", f"  method: {method}"]
        full = url if url.startswith(("http", "{{")) else "{{base_url}}" + url
        out.append(f"  url: {json.dumps(full)}")
        if headers:
            out.append("  headers:")
            for key, value in headers.items():
                out += [f"    - name: {json.dumps(key)}", f"      value: {json.dumps(value)}"]
        if kind in ("json", "text"):
            out += ["  body:", f"    type: {kind}", f"    data: {scalar(data, 6)}"]
        elif kind == "file":
            out += [
                "  body:", "    type: file", "    data:",
                f"      - filePath: {json.dumps('fixtures/' + file)}",
                f"        contentType: {json.dumps(headers.get('Content-Type', ''))}",
                "        selected: true",
            ]
        if auth == "inherit":
            out.append("  auth: inherit")
        elif auth is not None:
            out += ["  auth:", "    type: bearer", f"    token: {json.dumps(auth)}"]

        assertions = []
        if isinstance(status, int):
            assertions.append(("res.status", "eq", str(status)))
        elif isinstance(status, str):
            assertions.append(("res.status", "in", status))
        if code:
            assertions.append(("res.body.code", "eq", code))
        out += ["", "runtime:"]
        scripts = [("before-request", before), ("after-response", after), ("tests", tests)]
        if any(script for _, script in scripts):
            out.append("  scripts:")
            for kind_, script in scripts:
                if script:
                    out += [f"    - type: {kind_}", f"      code: {scalar(script, 8)}"]
        if assertions:
            out.append("  assertions:")
            for expression, operator, value in assertions:
                out += [
                    f"    - expression: {expression}",
                    f"      operator: {operator}",
                    f"      value: {json.dumps(value)}",
                ]
        out += [
            "", "settings:", "  encodeUrl: false", f"  timeout: {timeout}",
            "  followRedirects: false", "  maxRedirects: 0",
        ]
        if docs:
            out += ["", f"docs: {scalar(docs, 2)}"]
        (self.path / f"{name}.yml").write_text("\n".join(out) + "\n")

    # ---- shared setup and teardown -----------------------------------------

    def account(self) -> None:
        """Register a fresh user and sign in, so the folder runs on its own."""
        self.add(
            "Setup - register", "POST", "/users", status=201, auth=None,
            body={"username": "{{username}}", "email": "{{username}}@example.com", "password": "{{password}}"},
            before=f'bru.setVar("username", "qa-{self.code.lower()}-" + Date.now());',
            after='bru.setVar("user_id", res.getBody().id);',
            label="00a",
        )
        self.add(
            "Setup - sign in", "POST", "/sessions", status=201, auth=None,
            body={"username": "{{username}}", "password": "{{password}}"},
            after='bru.setVar("token", res.getBody().token);',
            label="00b",
        )

    def llm(self) -> None:
        """A credential whose endpoint can never translate, and settings that use it."""
        self.add(
            "Setup - credential with a dummy endpoint", "POST", "/llm-credentials", status=201,
            body={"name": "qa", "provider": "openai", "base_url": "https://example.com/v1", "api_key": "sk-qa-not-a-real-key"},
            after='bru.setVar("credential_id", res.getBody().id);',
            docs="example.com is reserved for tests. Nothing is billed, and runs with text fail with translation_failed.",
            label="00c",
        )
        self.add(
            "Setup - use it for every step", "PUT", "/llm-settings", status=200,
            body={"default": {"credential_id": "{{credential_id}}", "model": "qa-model"}},
            label="00d",
        )

    def upload(self, fixture: str, variable: str, label: str) -> None:
        self.add(
            f"Setup - upload {fixture}", "POST", "/files", status="200, 201", file=fixture,
            content_type="application/pdf", headers={"X-File-Name": fixture},
            after=f'bru.setVar("{variable}", res.getBody().id);',
            label=label,
        )

    def teardown(self) -> None:
        cleanup = CALL + r"""const token = bru.getVar("token");
for (let i = 0; i < 60; i++) {
  const page = await call("GET", "/runs?limit=200", { token });
  const active = ((page.body && page.body.items) || []).filter((r) => ["queued", "running"].includes(r.status));
  if (!active.length) break;
  for (const run of active.sort((a) => (a.status === "queued" ? -1 : 1))) {
    await call("POST", "/runs/" + run.id + "/cancel", { token });
  }
  await bru.sleep(1000);
}"""
        self.add(
            "Teardown - cancel runs and delete the account", "POST", "/users/me/delete", status=204,
            body={"password": "{{password}}"}, before=cleanup, label="99",
        )


def wait_for(variable: str, states: str = '["completed", "failed", "canceled"]', seconds: int = 90) -> str:
    """Script that polls a run until it reaches one of the states."""
    return CALL + f"""for (let i = 0; i < {seconds}; i++) {{
  const r = await call("GET", "/runs/" + bru.getVar("{variable}"), {{ token: bru.getVar("token") }});
  if (r.body && {states}.includes(r.body.status)) break;
  await bru.sleep(1000);
}}"""

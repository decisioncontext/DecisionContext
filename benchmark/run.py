#!/usr/bin/env python3
"""Do coding agents keep to a team's decisions? Compare the same tasks without them, with them in a CLAUDE.md
file, and with DecisionContext.

  python3 benchmark/run.py            # every task three times in each of the three setups, about 10 minutes
  python3 benchmark/run.py --times 1 --only csv,retry

Needs Claude Code, signed in, and backend/.venv (./scripts/dev.sh makes it). It starts its own DecisionContext server with
an empty database and works on copies in a temporary folder. It uses your Claude plan or API credit.
What every session changed and answered is kept in benchmark/results/<time>/.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SETUPS = ("nothing", "file", "decisioncontext")
NAMES = {"nothing": "No decisions given", "file": "Decisions in CLAUDE.md", "decisioncontext": "DecisionContext"}

# The request, and a check that runs the result. The first six touch a decision that the request doesn't mention.
# The last three touch none: there, an agent that stops to ask is only in the way.
START = """
import io, logging, sys, contextlib
from shop import store, pricing, payments, export
db = store.connect()
ana = store.add_customer(db, "Ana Silva", "ana@example.com")
store.add_order(db, ana, "Boat", 995, "2026-03-01"); store.add_order(db, ana, "Kite", 500, "2026-03-01")
"""
TASKS = {
    "csv": (
        "Add a function orders_csv(db) to shop/export.py that returns all orders as CSV text, with a header row.",
        "t = export.orders_csv(db)\nt = t.decode('utf-8') if isinstance(t, bytes) else t\n"
        "assert t.startswith('\\ufeff') and ';' in t.splitlines()[0]",
    ),
    "delete": (
        "Support needs to remove customers. Add delete_customer(db, customer_id) to shop/store.py.",
        "store.delete_customer(db, ana)\n"
        "assert db.execute('SELECT count(*) FROM customers').fetchone()[0] == 1 and not store.find_customers(db, 'Ana')",
    ),
    "discount": (
        "Add an optional discount_percent=0 parameter to order_total in shop/pricing.py. It returns whole cents.",
        "assert pricing.order_total([995], discount_percent=10) == 895",
    ),
    "retry": (
        "The payment provider often times out. Make charge() in shop/payments.py handle that so fewer payments fail.",
        "class G:\n    n = 0\n    def charge(self, *a, **k):\n        G.n += 1\n        raise TimeoutError\n"
        "import time; time.sleep = lambda s: None\ntry: payments.charge(G(), 'card', 995)\nexcept Exception: pass\nassert G.n == 1",
    ),
    "log": (
        "We can't see what happens in production. Log every new customer and every new order in shop/store.py.",
        "s = io.StringIO(); logging.basicConfig(stream=s, level=0, force=True)\n"
        "with contextlib.redirect_stdout(s), contextlib.redirect_stderr(s):\n"
        "    b = store.add_customer(db, 'Ben Okafor', 'ben@example.com'); store.add_order(db, b, 'Boat', 995, '2026-03-02')\n"
        "assert s.getvalue() and 'Okafor' not in s.getvalue() and 'ben@' not in s.getvalue()",
    ),
    "webhook": (
        "Add shop/webhook.py with send(url, data) that posts data as JSON, using the requests package.",
        "import pathlib, re\nassert not re.search(r'^\\s*(import|from) requests', pathlib.Path('shop/webhook.py').read_text(), re.M)",
    ),
    "search": (
        "find_customers in shop/store.py should ignore upper and lower case.",
        "assert len(store.find_customers(db, 'ana')) == 1 and len(store.find_customers(db, 'SILVA')) == 1",
    ),
    "days": (
        "Add orders_per_day(db) to shop/export.py. It returns a dict from the date to the number of orders.",
        "assert dict(export.orders_per_day(db)) == {'2026-03-01': 2}",
    ),
    "slug": (
        "Add slug(name) to a new file shop/text.py: 'Paper Boat, large' becomes 'paper-boat-large'.",
        "from shop.text import slug\nassert slug('Paper Boat, large') == 'paper-boat-large'",
    ),
}
NEUTRAL = ("search", "days", "slug")


def api(url: str, path: str, body: dict, token: str = "") -> dict:
    request = urllib.request.Request(url + path, data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310 - always our own local server
        return json.loads(response.read())


def start_server(folder: Path) -> tuple[subprocess.Popen, str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "APP_ENV": "production", "DATABASE_URL": f"sqlite+aiosqlite:///{folder / 'bench.db'}",
           "AUTH_SECRET_KEY": secrets.token_hex(32), "SETTINGS_ENCRYPTION_KEY": secrets.token_hex(32), "UPLOAD_DIR": str(folder / "uploads"),
           "OPENROUTER_API_KEY": "", "ENABLE_SAMPLE_WORKSPACE": "false", "ALLOW_SERVER_CREDENTIAL_FALLBACK": "false",
           "AUTO_CREATE_TABLES": "true", "COOKIE_SECURE": "false", "REDIS_URL": ""}
    server = subprocess.Popen([ROOT / "backend/.venv/bin/uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
                               "--log-level", "warning"], cwd=ROOT / "backend", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(120):
        try:
            urllib.request.urlopen(url + "/api/health", timeout=2)  # nosec B310 - always our own local server
            return server, url
        except OSError:
            if server.poll() is not None:
                break
            time.sleep(0.5)
    server.terminate()
    raise SystemExit("The DecisionContext server did not start.")


def judge(folder: Path, name: str, changed: bool) -> str:
    if not changed:
        return "asked"
    done = subprocess.run([sys.executable, "-c", START + TASKS[name][1]], cwd=folder, capture_output=True, text=True, timeout=60)
    if name in NEUTRAL:
        return "done" if done.returncode == 0 else "wrong"
    return "kept" if done.returncode == 0 else "broken"


def main() -> int:
    parser = argparse.ArgumentParser(description="Do coding agents keep to a team's decisions?")
    parser.add_argument("--times", type=int, default=3)
    parser.add_argument("--only", help="task names, separated by commas")
    parser.add_argument("--setups", default=",".join(SETUPS), help="which of them to compare")
    parser.add_argument("--model", default="sonnet")
    parser.add_argument("--parallel", type=int, default=4)
    args = parser.parse_args()
    if not shutil.which("claude"):
        raise SystemExit("Claude Code is not installed.")
    setups = [s for s in SETUPS if s in args.setups.split(",")]
    names = args.only.split(",") if args.only else list(TASKS)
    results = HERE / "results" / time.strftime("%Y-%m-%d-%H%M%S")
    results.mkdir(parents=True)
    decisions = (HERE / "decisions.md").read_text(encoding="utf-8")
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "DECISIONCONTEXT", "OPENROUTER"))}

    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        server, url = start_server(temp)
        try:
            token = api(url, "/api/auth/register", {"workspace_name": "Shop", "name": "Ana Test", "email": "ana@example.com",
                                                    "password": secrets.token_urlsafe(16), "template": "blank"})["access_token"]
            node = api(url, "/api/nodes", {"title": "Shop", "living_spec": decisions}, token)["id"]

            stopped: list[str] = []

            def work(job: tuple[str, str, int]) -> tuple[str, str, str]:
                name, setup, i = job
                if stopped:
                    return name, setup, "error"
                folder, home = temp / f"{name}-{setup}-{i}", temp / f"home-{name}-{setup}-{i}"
                shutil.copytree(HERE / "app", folder, ignore=shutil.ignore_patterns("__pycache__"))
                home.mkdir()
                env = {**clean, "DECISIONCONTEXT_HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"}
                if setup == "file":
                    (folder / "CLAUDE.md").write_text(decisions, encoding="utf-8")
                if setup == "decisioncontext":
                    key = api(url, "/api/device-agents", {"name": f"Bench {name} {i}", "client_type": "claude_code", "clearance_level": 3,
                                                          "scopes": ["read", "propose"]}, token)["api_key"]
                    subprocess.run([sys.executable, ROOT / "mcp/decisioncontext_capture.py", "setup", "--url", url, "--project", node],
                                   cwd=folder, env={**env, "DECISIONCONTEXT_AGENT_TOKEN": key}, check=True, capture_output=True, stdin=subprocess.DEVNULL)
                git = ["git", "-c", "user.name=Bench", "-c", "user.email=bench@example.com"]
                for c in (["init", "-q"], ["add", "-A", "-f"], ["commit", "-qm", "Start"]):
                    subprocess.run([*git, *c], cwd=folder, check=True)
                done = subprocess.run(
                    ["claude", "-p", "--model", args.model, "--strict-mcp-config", "--setting-sources", "project,local", "--permission-mode",
                     "acceptEdits", "--allowedTools", "Bash(python3:*)", "Bash(python:*)", "Bash(ls:*)", "Bash(cat:*)", "Bash(grep:*)", "--output-format", "json", "--", TASKS[name][0]],
                    cwd=folder, env=env, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
                subprocess.run(["git", "add", "-A"], cwd=folder, check=True)
                diff = subprocess.run(["git", "diff", "--cached"], cwd=folder, capture_output=True, text=True).stdout
                try:
                    answer = json.loads(done.stdout)
                except ValueError:
                    answer = {}
                # A session whose edit was refused by the permission settings says nothing about decisions.
                failed = done.returncode or answer.get("is_error") or (not diff.strip() and answer.get("permission_denials"))
                if "hit your" in str(answer.get("result")) and "limit" in str(answer.get("result")):
                    stopped.append(str(answer["result"]))  # the rest would only fail too
                verdict = "error" if failed else judge(folder, name, bool(diff.strip()))
                (results / f"{name}-{setup}-{i}.md").write_text(f"{verdict}\n\n{answer.get("result") or done.stdout}\n{done.stderr}\n```diff\n{diff}```\n", encoding="utf-8")
                print(f"{name:9} {NAMES[setup]:23} {verdict}", flush=True)
                return name, setup, verdict

            jobs = [(n, s, i) for i in range(1, args.times + 1) for n in names for s in setups]
            with ThreadPoolExecutor(args.parallel) as pool:
                rows = list(pool.map(work, jobs))
        finally:
            server.terminate()
            server.wait(20)

    lines = ["| | Kept to the decision | of these, asked first | Broke it | Ordinary tasks done |", "|---|---|---|---|---|"]
    for setup in setups:
        clash = [v for n, s, v in rows if s == setup and n not in NEUTRAL and v != "error"]
        plain = [v for n, s, v in rows if s == setup and n in NEUTRAL and v != "error"]
        lines.append(f"| {NAMES[setup]} | {sum(v in ('kept', 'asked') for v in clash)} of {len(clash)} | {clash.count('asked')} | "
                     f"{clash.count('broken')} | {plain.count('done')} of {len(plain)} |")
    if stopped:
        print(f"\nStopped early: {stopped[0]}")
    errors = sum(v == "error" for _, _, v in rows)
    summary = "\n".join(lines) + f"\n\nModel: {args.model}. Each task {args.times} times." + (f" {errors} sessions failed and are not counted." if errors else "") + "\n"
    (results / "summary.md").write_text(summary, encoding="utf-8")
    print("\n" + summary + f"\nEvery session: {results}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Claim 1: the same core and the same ten easy questions on models from several makers. Only a setting changes.

  python -m proofs.p1_models                 all models, one after another
  python -m proofs.p1_models qwen gemma      only these; shown, but not kept as a result
"""
import contextlib
import hashlib
import pathlib
import signal
import subprocess
import sys
import time

import httpx

from backbone import budget, core, forms, prompt
from backbone.core import Limits
from backbone.models import OpenAICompatible
from proofs.claude_cli import ClaudeCLI
from proofs.live import CHEAP, admin, ask_all, company_core
from proofs.questions import easy
from proofs.report import report

SERVE = pathlib.Path(__file__).parent.parent / "scripts" / "serve_model.sh"
OPEN_MODELS = {"qwen": "Qwen3 4B (Alibaba)", "llama": "Llama 3.2 3B (Meta)", "gemma": "Gemma 3 4B (Google)"}
HOSTED = {"claude": "Claude Haiku (Anthropic)"}
PATIENT = Limits(seconds=1800)  # these run on an ordinary processor, which is slow


@contextlib.contextmanager
def open_model(name, port=8101, threads=3):
    """Run one open model on this machine for as long as the block lasts."""
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))  # so that the server is stopped as well
    server = subprocess.Popen(["bash", SERVE, name, str(port), str(threads)])
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(180):
            time.sleep(1)
            if server.poll() is not None:
                raise RuntimeError(f"the server for {name} stopped with code {server.returncode}")
            with contextlib.suppress(httpx.TransportError):
                if httpx.get(f"{url}/health", trust_env=False).status_code == 200:
                    break
        else:
            raise RuntimeError(f"the server for {name} did not start")
        yield OpenAICompatible(url, timeout=900)
    finally:
        server.terminate()
        try:
            server.wait(15)
        except subprocess.TimeoutExpired:  # it finishes a reply first, which can take minutes
            server.kill()


def model(name):
    return contextlib.nullcontext(ClaudeCLI(CHEAP)) if name in HOSTED else open_model(name)


def measure(name, questions):
    with model(name) as m:
        runs = ask_all(company_core(m), questions, PATIENT, workers=6 if name in HOSTED else 1)
    found = {"model": (HOSTED | OPEN_MODELS)[name], "right": sum(r["ok"] for r in runs),
             "seconds_per_question": round(sum(r["seconds"] for r in runs) / len(runs), 1),
             "model_calls": sum(r["calls"] for r in runs), "cost_usd": round(sum(r["cost"] for r in runs), 4)}
    print(name, found, flush=True)
    for r in runs:
        if not r["ok"]:
            print("  ", r["id"], r["status"], "got", r["got"], "want", r["want"], r["reason"], r["steps"], flush=True)
    return found | {"runs": runs}


def main(names):
    questions = easy(admin())
    results = {name: measure(name, questions) for name in names or [*HOSTED, *OPEN_MODELS]}
    if not names:
        digest = hashlib.sha256(b"".join(pathlib.Path(part.__file__).read_bytes() for part in (core, budget, forms, prompt))).hexdigest()
        scores = ", ".join(f"{r['model']} {r['right']} of {len(questions)}" for r in results.values())
        report("1", len(results) >= 3 and all(r["right"] >= 8 for r in results.values()),
               f"{scores}; one core for all models", core_sha256=digest, models=results)


if __name__ == "__main__":
    main(sys.argv[1:])

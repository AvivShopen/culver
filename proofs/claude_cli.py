"""Claude through the `claude` command, for the proofs only: it needs no key, but it is slower and not made for a product."""
import json
import subprocess
import tempfile

from culver.models._image import read_image
from culver.settings import CLAUDE


class ClaudeCLI:
    """The command is started for every call, with its own tools switched off."""

    def __init__(self, model="claude-haiku-5-5", timeout=120, effort=CLAUDE["effort"]):
        self.model, self.timeout, self.effort = model, timeout, effort
        self.cwd = tempfile.mkdtemp(prefix="culver-")

    def _call(self, system, schema, stdin, extra=()):
        cmd = ["claude", "-p", "--model", self.model, "--system-prompt", system, "--tools", "",
               "--json-schema", json.dumps(schema), "--no-session-persistence", "--strict-mcp-config", *extra]
        if self.effort:
            cmd += ["--effort", self.effort]
        p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=self.timeout, cwd=self.cwd)
        lines = [line for line in p.stdout.splitlines() if line.startswith("{")]
        d = json.loads(lines[-1]) if lines else {}
        if d.get("is_error") or d.get("structured_output") is None:
            raise RuntimeError(f"claude: {(d.get('result') or p.stderr or 'no output')[:200]}")
        return d["structured_output"], d.get("total_cost_usd", 0.0)

    def next(self, system, transcript, schema):
        return self._call(system, schema, transcript, ["--output-format", "json"])

    def look(self, path, question):
        kind, data = read_image(path)
        msg = {"type": "user", "message": {"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}},
            {"type": "text", "text": question}]}}
        out, cost = self._call("Describe exactly what the image shows. Copy numbers and names precisely.",
                               {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
                               json.dumps(msg) + "\n",
                               ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"])
        return out["text"], cost

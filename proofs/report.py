"""Every proof ends here: print the result and keep it as a file."""
import datetime
import json
import os

OUT = os.path.join(os.path.dirname(__file__), "results")


def report(claim, passed, summary, file=None, **data):
    """file: a name of its own for the result, so that it does not replace one that has to be kept."""
    os.makedirs(OUT, exist_ok=True)
    rec = {"claim": claim, "passed": bool(passed), "summary": summary,
           "when": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"), **data}
    with open(os.path.join(OUT, f"claim_{file or claim}.json"), "w") as f:
        json.dump(rec, f, indent=1, default=str)
    with open(os.path.join(OUT, "history.jsonl"), "a") as f:  # every run is kept, including failed ones
        f.write(json.dumps({k: rec[k] for k in ("claim", "passed", "when", "summary")}) + "\n")
    print(f"CLAIM {claim}: {'PASS' if passed else 'FAIL'} - {summary}")

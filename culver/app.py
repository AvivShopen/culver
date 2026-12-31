"""Culver inside your own app.

    from culver import Culver, Documents, SQLite

    culver = Culver(SQLite("shop.db", tables=["orders"]), Documents("policies"))
    answer = culver.ask("May order 1042 still be sent back?")
    print(answer.output, answer.evidence)

examples/shop shows a whole app before and after.
"""
import json

from .core import Caller, Core, Request
from .permissions import RuleFile
from .settings import CLAUDE, make_model

# Everybody may ask about everything the app hands over, except rows that belong to others: that needs permissions of your own.
OPEN = [{"groups": ["everyone"], "action": "use", "type": "source", "ids": ["*"]},
        *({"groups": ["everyone"], "action": "read", "type": t, "ids": ["*"]} for t in ("document", "table", "image", "api"))]


class Culver:
    """knowledge: one or more sources, see culver/knowledge. model: Claude Haiku if nothing else is given.
    rules: texts that always apply. permissions: who may see what, see culver/permissions.
    store: where to keep what was asked, read and answered, see culver/runs.py. Without it nothing is kept."""

    def __init__(self, *knowledge, model=None, permissions=None, rules=(), store=None):
        if len({k.name for k in knowledge}) < len(knowledge):  # or the last of them would hide the others
            raise ValueError('two pieces of knowledge have the same name; give one another, such as name="handbook"')
        if isinstance(rules, str):
            raise ValueError('rules must be a list of texts, such as rules=["Prices are without tax."]')
        self.core = Core(model or make_model(CLAUDE), knowledge, RuleFile(OPEN) if permissions is None else permissions, rules, store)

    def ask(self, question, user=None, form=None, **more):
        """user: a Caller, whose claims decide which rows they see. form: a JSON schema or a Pydantic model; the output then
        has exactly that form. more: any other field of a Request. Look at the status before you use the output."""
        typed = hasattr(form, "model_json_schema")
        if typed:
            def fits(output):  # its own validators count too, and the model may correct what they refuse
                try:
                    form.model_validate_json(json.dumps(output))
                except ValueError as e:
                    return str(e)

            more["checks"] = fits, *more.get("checks", ())
        result = self.core.handle(Request(user or Caller("app"), question, form.model_json_schema() if typed else form, **more))
        if typed and result.status == "answered":
            result.output = form.model_validate_json(json.dumps(result.output))
        return result

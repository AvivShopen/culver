"""AI models. A model only has to return JSON that matches a schema.

Contract: next(system, transcript, schema) -> (dict, cost_in_dollars)
Optional: most(system, transcript, schema) -> the most dollars that next() can cost. A model that has it gets a fourth
          value in next(): the dollars this call must stay under, which can be less than most() if little is left.
Optional: look(image_path, question) -> (text, cost_in_dollars), and most_to_look(question) -> the most it can cost

With most(), a request never costs more than its limit. Without it, the core learns the price of a call only when the
call is over. It then guesses that the next one costs as much as the dearest so far, so the first call, or one call that
is dearer than all before, can pass the limit. A model that reports a cost of 0 has no cost limit at all.

A call that fails raises backbone.core.ModelError(message, cost). The asker sees the message, so it must not name
addresses. Any other error is logged and shown as "the model did not reply".
"""
from .claude import Claude
from .claude_cli import ClaudeCLI
from .openai_compatible import OpenAICompatible
from .scripted import Scripted

__all__ = ["Claude", "ClaudeCLI", "OpenAICompatible", "Scripted"]

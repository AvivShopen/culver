"""AI models. A model only has to return JSON that matches a schema.

Contract: next(system, transcript, schema) -> (dict, cost_in_dollars)
Optional: look(image_path, question) -> (text, cost_in_dollars)
"""
from .claude import Claude
from .claude_cli import ClaudeCLI
from .openai_compatible import OpenAICompatible
from .scripted import Scripted

__all__ = ["Claude", "ClaudeCLI", "OpenAICompatible", "Scripted"]

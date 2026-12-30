"""Permission systems. Each one answers a single question: may this caller do this to that?

Contract: allowed(caller, action, resource) -> bool, where resource is {"type": ..., "id": ...}

The question has the shape of AuthZEN 1.0, an open standard, so any system that speaks it plugs in
with only a URL. Anything unclear or unreachable means no.
"""
from .local import Everyone, RuleFile
from .remote import OPA, AuthZEN

__all__ = ["OPA", "AuthZEN", "Everyone", "RuleFile"]

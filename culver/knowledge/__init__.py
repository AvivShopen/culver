"""Kinds of knowledge. A source checks permissions before anything reaches the model.

Contract:
  name                              unique, shown to the model
  describe(caller, allow) -> str    what it holds and how to ask, limited to what this caller may know
  fetch(caller, text, allow) -> [Item]    raise SourceError with a message the model can act on
"""
from .documents import Documents
from .images import Images
from .postgres import Postgres
from .tables import Tables
from .web_api import WebAPI

__all__ = ["Documents", "Images", "Postgres", "Tables", "WebAPI"]

"""Kinds of knowledge. A source checks permissions before anything reaches the model.

Contract:
  name                              unique, shown to the model
  describe(caller, allow) -> str    what it holds and how to ask, limited to what this caller may know
  fetch(caller, text, allow) -> [Item]    raise SourceError with a message the model can act on

A source can also have these:
  first_look(caller, question, allow) -> [text]    what to fetch before the model is asked, the most useful first. The
                                    texts go through fetch() like any other, so permissions hold there as always
  read_ahead() -> (how many, dollars)    read once, when the server starts, what takes long to read
  most(caller, text) -> dollars     what a fetch can cost at most. The same for something that this caller may not see
"""
from .documents import Documents
from .images import Images
from .postgres import Postgres
from .sqlite import SQLite
from .tables import Tables
from .web_api import WebAPI

__all__ = ["Documents", "Images", "Postgres", "SQLite", "Tables", "WebAPI"]

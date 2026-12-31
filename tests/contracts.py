"""What every adapter must do, whoever wrote it. A new adapter only has to pass these to fit in."""
import jsonschema
import pytest

from culver.core import Item, SourceError

FORM = {"type": "object", "properties": {"action": {"type": "string"}}, "required": ["action"]}


def source_contract(source, allowed, denied, good_input, secret):
    """allowed and denied are (caller, allow) pairs; secret is text only the first may see."""
    assert source.name and isinstance(source.name, str)
    assert isinstance(source.describe(*allowed), str)
    items = source.fetch(allowed[0], good_input, allowed[1])
    assert items and all(isinstance(i, Item) and i.ref and i.content for i in items)
    assert secret in "\n".join(i.content for i in items)
    assert secret not in source.describe(*denied)
    try:
        seen = "\n".join(i.content for i in source.fetch(denied[0], good_input, denied[1]))
    except SourceError as e:
        seen = str(e)
    assert secret not in seen, "a caller without permission saw protected content"
    odd_ones = ("", "\x00", "'; --", "../../etc/passwd", "x" * 5000)
    for question in (good_input, secret, *odd_ones) if hasattr(source, "first_look") else ():
        source.first_look(allowed[0], question, allowed[1])
        for text in source.first_look(denied[0], question, denied[1]):
            assert isinstance(text, str) and (secret not in text or secret in question)
            try:
                assert secret not in "\n".join(i.content for i in source.fetch(denied[0], text, denied[1])), "looking ahead showed protected content"
            except SourceError:
                pass
    for odd in odd_ones:
        try:
            assert isinstance(source.fetch(allowed[0], odd, allowed[1]), list)
        except SourceError as e:
            assert str(e), "a refusal needs a message the model can act on"


def permission_contract(system, yes, no):
    """yes and no are (caller, action, resource) questions."""
    assert system.allowed(*yes) is True
    assert system.allowed(*no) is False
    caller, action, resource = yes
    assert system.allowed(caller, "no-such-action", resource) is False
    assert system.allowed(caller, action, {"type": "no-such-type", "id": "x"}) is False


def model_contract(model):
    reply, cost = model.next("system text", "transcript", FORM)
    jsonschema.validate(reply, FORM)
    assert isinstance(cost, (int, float)) and cost >= 0
    if hasattr(model, "most"):  # then it must also accept a limit, and what it asked for must be enough
        most = model.most("system text", "transcript", FORM)
        assert most >= 0
        model.next("system text", "transcript", FORM, most)


contract = pytest.mark.contract

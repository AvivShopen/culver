"""Permissions that need no server."""


class Everyone:
    """No restrictions. For single-user and public setups."""

    def allowed(self, caller, action, resource):
        return True


def _check(grant, number):
    """A list written as plain text would still work, but wrongly: "hr" is also in the text "hr-handbook"."""
    where = f"permission {number} in the settings file"
    if not isinstance(grant, dict) or set(grant) != {"groups", "action", "type", "ids"}:
        raise ValueError(f'{where} must have exactly these parts: "groups", "action", "type", "ids"')
    for key in ("groups", "ids"):
        if not isinstance(grant[key], list | tuple | set) or not all(isinstance(v, str) for v in grant[key]):
            raise ValueError(f'"{key}" of {where} must be a list of texts, such as ["hr"], but it is {grant[key]!r}')
    for key in ("action", "type"):
        if not isinstance(grant[key], str):
            raise ValueError(f'"{key}" of {where} must be one text, but it is {grant[key]!r}')


class RuleFile:
    """Permissions from a settings file: [{"groups": [...], "action": "...", "type": "...", "ids": [...]}]"""

    def __init__(self, grants):
        for number, grant in enumerate(grants, 1):
            _check(grant, number)
        self.grants = grants

    def allowed(self, caller, action, resource):
        groups = caller.claims.get("groups") or []
        groups = {groups} if isinstance(groups, str) else set(groups)  # some sign-in systems send a single group as text
        return any((groups | {"everyone"}) & set(g["groups"]) and g["action"] == action and g["type"] == resource["type"]
                   and (resource["id"] in g["ids"] or "*" in g["ids"]) for g in self.grants)

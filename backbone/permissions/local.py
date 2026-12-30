"""Permissions that need no server."""


class Everyone:
    """No restrictions. For single-user and public setups."""

    def allowed(self, caller, action, resource):
        return True


class RuleFile:
    """Permissions from a settings file: [{"groups": [...], "action": "...", "type": "...", "ids": [...]}]"""

    def __init__(self, grants):
        self.grants = grants

    def allowed(self, caller, action, resource):
        groups = set(caller.claims.get("groups", [])) | {"everyone"}
        return any(groups & set(g["groups"]) and g["action"] == action and g["type"] == resource["type"]
                   and (resource["id"] in g["ids"] or "*" in g["ids"]) for g in self.grants)

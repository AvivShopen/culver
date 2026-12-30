"""Permission servers, asked over HTTP. No clear yes means no."""
import httpx


class _Remote:
    def __init__(self, url, **kw):
        self.url = url.rstrip("/")
        self.http = httpx.Client(timeout=5, trust_env=not url.startswith("http://127."), **kw)

    def allowed(self, caller, action, resource):
        try:
            r = self.http.post(self.url + self.path, json=self.body(caller, action, resource))
            reply = r.json()
            return r.status_code == 200 and isinstance(reply, dict) and reply.get(self.key) is True
        except (httpx.HTTPError, ValueError):
            return False


class AuthZEN(_Remote):
    """Any server that implements the OpenID AuthZEN Authorization API 1.0."""
    path, key = "/access/v1/evaluation", "decision"

    def body(self, caller, action, resource):
        return {"subject": {"type": "user", "id": caller.id}, "action": {"name": action},
                "resource": {"type": resource["type"], "id": resource["id"]}}


class OPA(_Remote):
    """Open Policy Agent, through its data API."""
    path, key = "", "result"

    def body(self, caller, action, resource):
        return {"input": {"user": caller.id, "groups": caller.claims.get("groups", []),
                          "action": action, "resource": resource}}

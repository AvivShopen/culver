"""Download files from a public Docker Hub image or model, without a Docker daemon.

usage: oci_pull.py REPO TAG OUTDIR [--layers]   (--layers unpacks a linux/amd64 image)
"""
import hashlib
import json
import os
import sys
import tarfile
import urllib.request

REPO, TAG, OUT = sys.argv[1:4]
UNPACK = "--layers" in sys.argv
ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json"])

class NoAuthRedirect(urllib.request.HTTPRedirectHandler):
    """Blob downloads redirect to storage that rejects the registry token."""
    def redirect_request(self, *a):
        r = super().redirect_request(*a)
        if r: r.headers.pop("Authorization", None); r.unredirected_hdrs.pop("Authorization", None)
        return r

opener = urllib.request.build_opener(NoAuthRedirect)

def token():
    u = f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{REPO}:pull"
    return json.load(opener.open(u))["token"]

def get(path):
    q = urllib.request.Request(f"https://registry-1.docker.io/v2/{REPO}/{path}",
                               headers={"Authorization": f"Bearer {token()}", "Accept": ACCEPT})
    return opener.open(q)

m = json.load(get(f"manifests/{TAG}"))
if "manifests" in m:
    pick = [x for x in m["manifests"] if x.get("platform", {}).get("architecture") == "amd64"] or m["manifests"]
    m = json.load(get(f"manifests/{pick[0]['digest']}"))
os.makedirs(OUT, exist_ok=True)
for layer in m["layers"]:
    mt, digest, size = layer["mediaType"], layer["digest"], layer["size"]
    name = os.path.join(OUT, mt.split(".")[-1].split("+")[0] + "-" + digest[7:19])
    if "license" in mt: continue
    if not (os.path.exists(name) and os.path.getsize(name) == size):
        h = hashlib.sha256()
        with get(f"blobs/{digest}") as r, open(name, "wb") as f:
            while chunk := r.read(1 << 20): f.write(chunk); h.update(chunk)
        assert "sha256:" + h.hexdigest() == digest, "checksum mismatch"
    print(f"{mt}  {size/1e6:.0f} MB  {name}", flush=True)
    if UNPACK:
        with tarfile.open(name) as t:
            files = [x for x in t.getmembers() if x.isreg() or x.isdir()]  # skip device nodes and links
            t.extractall(os.path.join(OUT, "root"), members=files, filter="data")

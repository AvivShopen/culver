"""Reading a picture for a model."""
import base64
import mimetypes


def read_image(path):
    kind = mimetypes.guess_type(path)[0] or "image/png"
    with open(path, "rb") as f:
        return kind, base64.b64encode(f.read()).decode()

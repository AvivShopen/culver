"""The culver command.

    culver demo                  an invented café with two shops, to see what this is
    culver start ~/my-notes      your own folder of .md, .txt, .pdf and .csv files, just for you
    culver new my-setup          a copy of the café to change into your own setup, with people and who may see what
    culver start my-setup        start that setup
    culver ask "a question"      ask a running server from the command line

It answers only on this machine. With Claude, a question and the knowledge that matches it are sent to Anthropic, and at
the start your pictures, if there are any, to have them read once.
With --ollama MODEL everything stays here.
"""
import argparse
import contextlib
import logging
import os
import shutil
import socket
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .channels import cli, make_app
from .settings import FILE, SettingsError, from_folder, load, make_model

DEMO = Path(__file__).parent / "demo"
YES = {"type": "object", "properties": {"ready": {"type": "boolean"}}, "required": ["ready"], "additionalProperties": False}


def set_up(path, model=None):
    """A settings file, a folder with one, or a folder of plain files."""
    path = Path(path).expanduser()
    if path.is_file():
        return load(path, model)
    if not path.is_dir():
        raise SettingsError(f"there is no file or folder {path}")
    return load(path / FILE, model) if (path / FILE).is_file() else from_folder(path, model)


def try_model(model):
    """One tiny question now is better than a puzzling failure on the first real one."""
    try:
        model.next("Reply in JSON.", "Are you ready?", YES)
    except Exception as e:
        raise SettingsError(f"the model did not answer: {e}\n\nFor Claude, sign in with `ant auth login` or set ANTHROPIC_API_KEY."
                            "\nFor Ollama, see that it is running and has the model: ollama pull MODEL") from None


def new(folder):
    folder = Path(folder).expanduser()
    if folder.exists():
        raise SettingsError(f"{folder} is already there, and nothing in it should be overwritten")
    shutil.copytree(DEMO, folder)
    print(f"Your setup is in {folder}. Change {folder / FILE} and the files next to it, then:\n\n    culver start {folder}\n")


def listen(port):
    sock = socket.socket()
    if os.name != "nt":  # elsewhere this only shortens the wait after a restart; on Windows two programs could share the port
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        raise SettingsError(f"port {port} is taken by another program: try --port {port + 1}") from None
    return sock


def app_of(setup):
    app = make_app(setup.core, setup.keys, about=setup.about)
    # A web page elsewhere can point a name of its own at this machine and then ask in the visitor's browser. It would come
    # under that name, so only the names of this machine are answered.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    return app


def read_ahead(sources):
    """What takes long to read, such as pictures, is read once while nobody waits for it."""
    for source in sources:
        if hasattr(source, "read_ahead"):
            number, spent = source.read_ahead()
            print(f"Read {number} pictures of {source.name!r} for ${spent:.4f}, so nobody has to wait for that.", flush=True)


def serve(setup, port, browser=True):
    sock = listen(port)
    url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
    if len(setup.keys) == 1:  # behind the #, so it never leaves the browser
        url += f"#key={next(iter(setup.keys))}"
    logging.getLogger("mcp").setLevel(logging.WARNING)
    server = uvicorn.Server(uvicorn.Config(app_of(setup), log_level="warning", timeout_graceful_shutdown=1))
    print(f"\n{setup.about['title']} is ready:\n\n    {url}\n\nStop with Ctrl+C.", flush=True)
    if setup.about.get("people"):
        print("Whoever opens this page can be any of its people. For real use, take out switch_people and change the keys.", flush=True)
    threading.Thread(target=read_ahead, args=(list(setup.core.sources.values()),), daemon=True).start()
    if browser:
        threading.Timer(1, webbrowser.open, [url]).start()
    with contextlib.suppress(KeyboardInterrupt):
        server.run(sockets=[sock])


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["ask"]:
        return cli.main(argv[1:])
    p = argparse.ArgumentParser(prog="culver", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest="command", required=True, metavar="demo | start | new | ask")
    running = argparse.ArgumentParser(add_help=False)
    running.add_argument("--ollama", metavar="MODEL", help="use this model of an Ollama server on this machine")
    running.add_argument("--port", type=int, default=8000)
    running.add_argument("--no-browser", action="store_true", help="do not open the page")
    commands.add_parser("demo", parents=[running], help="an invented café")
    commands.add_parser("start", parents=[running], help="your own setup or folder").add_argument("path", nargs="?", default=".")
    commands.add_parser("new", help="a copy of the café to change").add_argument("folder")
    args = p.parse_args(argv)
    try:
        if args.command == "new":
            new(args.folder)
        else:
            model = make_model({"kind": "ollama", "name": args.ollama}) if args.ollama else None
            setup = set_up(DEMO if args.command == "demo" else args.path, model)
            try_model(setup.core.model)
            serve(setup, args.port, not args.no_browser)
    except SettingsError as e:
        print(f"culver: {e}", file=sys.stderr)
        return 1
    return 0

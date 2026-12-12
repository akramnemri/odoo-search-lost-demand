"""`uv run shop kibana import [--space ID]` (Task 4.1; dashboards since Task 4.5) and
`uv run shop kibana build
[--check]` (Task 4.8).

`build` writes `kibana/dashboards.ndjson` from `kibana_dashboards.py` (the dashboards as code); `--check` only
compares, for CI and tests: the file must be what the code builds.

Sends every kibana/*.ndjson to Kibana's saved-objects import API with the personal login of `.env` (role
`editor`, as the doctor's login check). Objects with the same id are replaced, so running it again is safe and
the repository wins over changes made in the browser. `es-setup` cannot do this: it ends before Kibana starts,
and the stack also runs without Kibana.

The data views go first: Kibana refuses a dashboard whose data view is neither in Kibana nor in the same file
(`missing_references`), so on a clean Kibana the order matters. `--space` imports into another Kibana space
(an existing one, checked first, for example an empty space to test the import as on a fresh Kibana).
"""

from __future__ import annotations

import base64
import json
import re
import sys
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shoptools import stack
from shoptools.envfile import parse_env

FOLDER = "kibana"
DATA_VIEWS = "data-views.ndjson"
DASHBOARDS = "dashboards.ndjson"
IMPORT_PATH = "/api/saved_objects/_import?overwrite=true"
SPACE_ID = re.compile(r"[a-z0-9_-]+")
TIMEOUT_SECONDS = 60.0


class KibanaError(Exception):
    """A clear message for the user; the command prints it and exits 1."""


@dataclass(frozen=True)
class Upload:
    body: bytes
    content_type: str


Send = Callable[[Upload], Any]


def multipart(file_name: str, content: bytes, boundary: str | None = None) -> Upload:
    boundary = boundary or uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{file_name}"\r\n'
        "Content-Type: application/ndjson\r\n\r\n"
    )
    return Upload(
        head.encode() + content + f"\r\n--{boundary}--\r\n".encode(),
        f"multipart/form-data; boundary={boundary}",
    )


def import_url(space: str | None = None) -> str:
    if space is None or space == "default":
        return stack.KIBANA_URL + IMPORT_PATH
    if not SPACE_ID.fullmatch(space):
        raise KibanaError(f"not a Kibana space id: {space!r} (lowercase letters, digits, '_' and '-')")
    return f"{stack.KIBANA_URL}/s/{space}{IMPORT_PATH}"


def import_order(files: list[Path]) -> list[Path]:
    """Data views first, then the other files by name."""
    return sorted(files, key=lambda file: (file.name != DATA_VIEWS, file.name))


def kibana_sender(repo_root: Path, space: str | None = None) -> Send:
    env_file = repo_root / ".env"
    env = parse_env(env_file.read_text(encoding="utf-8")) if env_file.is_file() else {}
    user, password = env.get("KIBANA_PERSONAL_USER"), env.get("KIBANA_PERSONAL_PASSWORD")
    if not user or not password:
        raise KibanaError(".env has no Kibana login: run `uv run shop env init`")
    auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
    url = import_url(space)
    if space is not None and space != "default":
        check_space(space, lambda path: _status(stack.KIBANA_URL + path, auth))

    def send(upload: Upload) -> Any:
        request = urllib.request.Request(url, data=upload.body, method="POST")
        request.add_header("Authorization", auth)
        request.add_header("Content-Type", upload.content_type)
        request.add_header("kbn-xsrf", "shop")
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:300]
            raise KibanaError(f"Kibana refused the import (HTTP {error.code}): {detail}") from error
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
            raise KibanaError(f"Kibana does not answer ({error}): `uv run shop up`") from error

    return send


def check_space(space: str, status_of: Callable[[str], int]) -> None:
    """Refuse a missing space: Kibana would store the objects in it anyway, where no one sees them."""
    status = status_of(f"/api/spaces/space/{space}")
    if status == 404:
        raise KibanaError(f"no Kibana space {space!r}: create it first (Stack Management > Spaces)")
    if status != 200:
        raise KibanaError(f"cannot read the Kibana space {space!r} (HTTP {status})")


def _status(url: str, auth: str) -> int:
    request = urllib.request.Request(url, method="GET")
    request.add_header("Authorization", auth)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return int(response.status)
    except urllib.error.HTTPError as error:
        return int(error.code)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise KibanaError(f"Kibana does not answer ({error}): `uv run shop up`") from error


def run_import(
    repo_root: Path,
    write: Callable[[str], object] = sys.stdout.write,
    send: Send | None = None,
    space: str | None = None,
) -> int:
    files = import_order(list((repo_root / FOLDER).glob("*.ndjson")))
    if not files:
        write(f"shop kibana import: no .ndjson file in {FOLDER}/\n")
        return 1
    failed = False
    try:
        send = send or kibana_sender(repo_root, space)
        for file in files:
            result = send(multipart(file.name, file.read_bytes()))
            errors = result.get("errors", [])
            write(f"{file.name}: {result.get('successCount', 0)} saved objects imported\n")
            for error in errors:
                reason = error.get("error", {}).get("type")
                write(f"  refused: {error.get('type')} {error.get('id')} ({reason})\n")
            # 200 with success false: some or all objects were refused.
            failed = failed or result.get("success") is not True
    except KibanaError as error:
        write(f"shop kibana import: {error}\n")
        return 1
    return 1 if failed else 0


def run_build(repo_root: Path, check: bool = False, write: Callable[[str], object] = sys.stdout.write) -> int:
    from shoptools import kibana_dashboards

    objects = kibana_dashboards.saved_objects()
    text = kibana_dashboards.ndjson(objects)
    target = repo_root / FOLDER / DASHBOARDS
    current = target.read_text(encoding="utf-8") if target.is_file() else ""
    if check:
        if current == text:
            write(f"{FOLDER}/{DASHBOARDS}: up to date ({len(objects)} saved objects)\n")
            return 0
        write(f"{FOLDER}/{DASHBOARDS}: differs from kibana_dashboards.py: run `uv run shop kibana build`\n")
        return 1
    target.write_text(text, encoding="utf-8", newline="\n")
    write(f"{FOLDER}/{DASHBOARDS}: {len(objects)} saved objects written\n")
    return 0

"""The README's quick start and the script that runs it on a new machine (Task 11.1)."""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("fresh_machine", ROOT / "scripts" / "fresh_machine.py")
fresh_machine = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fresh_machine)


def test_steps_are_read_in_order_and_unmarked_blocks_are_left_out():
    page = (
        "```bash\nskipped\n```\n\n<!-- fresh-machine: One -->\n```bash\na\nb | c\n```\n"
        "- item\n\n  <!-- fresh-machine: Two -->\n  ```bash\n  d\n  ```\n"
    )
    assert fresh_machine.read_steps(page) == [("One", ["a", "b | c"]), ("Two", ["d"])]


def test_a_mark_without_a_block_is_an_error():
    with pytest.raises(ValueError):
        fresh_machine.read_steps("<!-- fresh-machine: Lost -->\ntext\n")


def test_the_readme_covers_the_whole_setup():
    commands = [c for _, step in fresh_machine.read_steps(read("README.md")) for c in step]
    for needed in ("shop env init", "shop up", "shop db create", "shop import catalog", "shop index rebuild"):
        assert any(needed in command for command in commands), needed


def test_the_readme_names_the_pinned_odoo_image():
    base = re.search(r"^FROM (\S+)", read("docker/odoo/Dockerfile"), re.MULTILINE)[1]
    assert f"docker pull {base}\n" in read("README.md")


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")

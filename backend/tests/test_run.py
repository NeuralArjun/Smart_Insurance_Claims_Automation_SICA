"""The one-command start decides when to install packages and rebuild the web app."""
import importlib.util
import os
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "run.py"
_spec = importlib.util.spec_from_file_location("run_script", _SCRIPT)
run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run)


def test_packages_are_installed_only_when_the_list_changes(tmp_path):
    requirements, stamp = tmp_path / "requirements.txt", tmp_path / "stamp"
    requirements.write_text("fastapi\n")
    assert run.needs_install(requirements, stamp)

    stamp.write_text(run.fingerprint(requirements))

    assert not run.needs_install(requirements, stamp)
    requirements.write_text("fastapi\nhttpx\n")
    assert run.needs_install(requirements, stamp)


def test_web_app_is_rebuilt_when_it_is_missing_or_older_than_its_source(tmp_path):
    source, built = tmp_path / "src", tmp_path / "index.html"
    source.mkdir()
    page = source / "main.tsx"
    page.write_text("x")
    assert run.needs_build(source, built)

    built.write_text("x")
    os.utime(page, (1000, 1000))
    os.utime(built, (2000, 2000))
    assert not run.needs_build(source, built)

    os.utime(page, (3000, 3000))
    assert run.needs_build(source, built)

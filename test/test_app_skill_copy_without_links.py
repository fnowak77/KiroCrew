"""App skills on a data home whose filesystem refuses symlinks (FAT, exFAT on Linux).

``symlink`` answers EPERM there, so registration copies each skill to its namespaced
path and marks the copy, and everything that recognised an app skill by its link
recognises the marked copy too.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
from pathlib import Path

import pytest
from app_bridges_helpers import app_env_fixture  # noqa: F401
from app_bridges_helpers import _make_app_source

from kiro_crew import platform_compat
from kiro_crew.apps.bridges import _deregister_skills, _register_skills, reconcile_app_skills
from kiro_crew.apps.manager import APP_MANIFEST_FILENAME, install_app
from kiro_crew.apps.manifest import AppManifest
from kiro_crew.atomic_write import rename_with_retry
from kiro_crew.constants import APP_SKILL_COPY_MARKER
from kiro_crew.dashboard.handlers import skill_budget
from kiro_crew.skills import SkillsLoader

APP = "test-app"


def _refuse_links(monkeypatch: pytest.MonkeyPatch, code: int = errno.EPERM) -> None:
    def refused(_target: str, link: str) -> None:
        raise OSError(code, os.strerror(code), link)

    monkeypatch.setattr(platform_compat, "symlink_or_junction", refused)


def _install(tmp_path: Path, home: Path) -> Path:
    install_app(_make_app_source(tmp_path))
    return home / "apps" / APP


def _register(app_root: Path, left_out: list[str] | None = None) -> list[str]:
    manifest = AppManifest.from_json_file(app_root / APP_MANIFEST_FILENAME)
    return _register_skills(APP, manifest, app_root, left_out=left_out)


def _listed(home: Path) -> dict[str, dict[str, str]]:
    return json.loads((home / "skills" / ".app-skill-links.json").read_text())["links"]


def test_a_refused_link_registers_a_marked_copy(tmp_path, app_env, monkeypatch) -> None:
    app_root = _install(tmp_path, app_env["home"])
    _refuse_links(monkeypatch)
    left_out: list[str] = []

    assert _register(app_root, left_out) == [f"{APP}/my-skill"]

    copy = app_env["home"] / "skills" / APP / "my-skill"
    assert left_out == []
    assert not platform_compat.is_link_or_junction(copy)
    assert (copy / "SKILL.md").read_text().startswith("# My Skill")
    assert (copy / APP_SKILL_COPY_MARKER).is_file()
    # One entry only: a second copy would list the skill twice.
    assert not (app_env["home"] / "skills" / "my-skill").exists()
    assert _listed(app_env["home"]) == {f"{APP}/my-skill": {"app": APP}}


def test_reconcile_refreshes_the_copy_and_sweeps_a_dropped_skill(
    tmp_path, app_env, monkeypatch
) -> None:
    app_root = _install(tmp_path, app_env["home"])
    _refuse_links(monkeypatch)
    _register(app_root)
    namespace = app_env["home"] / "skills" / APP
    (app_root / "skills" / "my-skill" / "SKILL.md").write_text("# Second version")
    (namespace / "my-skill" / "gone.md").write_text("not in the app any more")

    assert reconcile_app_skills(APP) == [f"{APP}/my-skill"]
    assert (namespace / "my-skill" / "SKILL.md").read_text() == "# Second version"
    assert not (namespace / "my-skill" / "gone.md").exists()

    rename_with_retry(app_root / "skills" / "my-skill", app_root / "skills" / "renamed")
    manifest_path = app_root / APP_MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text())
    manifest["skills"] = ["skills/renamed"]
    manifest_path.write_text(json.dumps(manifest))

    assert reconcile_app_skills(APP) == [f"{APP}/renamed"]
    assert [entry.name for entry in namespace.iterdir()] == ["renamed"]


def test_deregister_removes_the_copy_and_keeps_an_unmarked_folder(
    tmp_path, app_env, monkeypatch
) -> None:
    app_root = _install(tmp_path, app_env["home"])
    _refuse_links(monkeypatch)
    _register(app_root)
    namespace = app_env["home"] / "skills" / APP
    (namespace / "sops").mkdir()

    assert _deregister_skills(APP) == 1

    assert [entry.name for entry in namespace.iterdir()] == ["sops"]
    assert (app_root / "skills" / "my-skill" / "SKILL.md").is_file()
    assert _listed(app_env["home"]) == {}


def test_a_link_inside_the_skill_is_not_followed(tmp_path, app_env, monkeypatch) -> None:
    app_root = _install(tmp_path, app_env["home"])
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("not the app's")
    platform_compat.symlink_or_junction(outside, app_root / "skills" / "my-skill" / "linked")
    _refuse_links(monkeypatch)

    assert _register(app_root) == [f"{APP}/my-skill"]

    copy = app_env["home"] / "skills" / APP / "my-skill"
    assert sorted(entry.name for entry in copy.iterdir()) == [APP_SKILL_COPY_MARKER, "SKILL.md"]


def test_a_copy_that_fails_is_left_out_and_leaves_nothing(tmp_path, app_env, monkeypatch) -> None:
    app_root = _install(tmp_path, app_env["home"])
    _refuse_links(monkeypatch)

    def full(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copytree", full)
    left_out: list[str] = []

    assert _register(app_root, left_out) == []
    assert left_out == [
        "skill 'skills/my-skill' was not registered: the copy failed (No space left on device)"
    ]
    assert not (app_env["home"] / "skills" / APP / "my-skill").exists()


def test_another_link_error_is_not_copied_around(tmp_path, app_env, monkeypatch) -> None:
    app_root = _install(tmp_path, app_env["home"])
    _refuse_links(monkeypatch, errno.EACCES)
    left_out: list[str] = []

    assert _register(app_root, left_out) == []
    assert "the link failed" in left_out[0]
    assert not (app_env["home"] / "skills" / APP / "my-skill").exists()


def test_the_copy_is_the_apps_skill_not_the_users(tmp_path, app_env, monkeypatch) -> None:
    app_root = _install(tmp_path, app_env["home"])
    _refuse_links(monkeypatch)
    _register(app_root)
    skill_file = app_env["home"] / "skills" / APP / "my-skill" / "SKILL.md"
    loader = SkillsLoader(install_builtins=False)
    try:
        row = {"key": f"{APP}/my-skill", "path": str(skill_file)}
        assert loader._is_user_authored(row) is False
        assert skill_budget._origin(loader, row["key"], skill_file, None) == "app"
        (skill_file.parent / APP_SKILL_COPY_MARKER).unlink()
        assert loader._is_user_authored(row) is True
    finally:
        loader.close()

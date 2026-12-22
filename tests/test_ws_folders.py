"""Workspace Mode on ordinary folders that are not Git working trees
(``workspace.vcs: none``) -- offline.

Reuses the WS-1 fixture, then removes the Git metadata so the folder is a
plain directory. The scripted fake Pi drives the real planning, launch, guard
policy, AIDO verification, review, acceptance and per-file apply path. No
model, no socket, no real project.
"""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

import pytest
import yaml

from ai_dev_orchestrator.agent import run_dir as rd
from ai_dev_orchestrator.agent import workspace_mode as wm
from ai_dev_orchestrator.agent.config import load_agent_config
from ai_dev_orchestrator.agent.session import accept_session, approve_session_by_authorization, run_session
from ai_dev_orchestrator.agent.workspace import AgentWorkspaceRefused, observe_workspace

from test_ws1_workspace_mode import (  # noqa: F401 - fixtures and helpers
    APPROVE, ENV, OPS, OPS_SUB, Out, _defaults, _roots, answers, env, plan, plan_reply, session_auth,
)

TEST_SUB_ONLY = ("import unittest\n\nfrom calc import ops\n\n\nclass T(unittest.TestCase):\n"
                 "    def test_sub(self):\n        self.assertEqual(ops.sub(5, 3), 2)\n")


def _rmtree(path: Path) -> None:
    def onerror(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onerror=onerror)


@pytest.fixture
def folder(env):
    """The WS-1 workspace as an ordinary folder: no .git, plus generated and
    package directories that no .gitignore hides any more."""
    _rmtree(env.repo / ".git")
    (env.repo / "node_modules" / "pkg").mkdir(parents=True)
    (env.repo / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
    (env.repo / "build").mkdir()
    (env.repo / "build" / "out.txt").write_text("generated\n", encoding="utf-8")
    return env


def folder_profile(env, **overrides):
    return env.write_profile(**{"workspace": {"exclude": ["build/", "ignored_dir/"], "vcs": "none"}, **overrides})


def test_the_snapshot_is_a_filesystem_walk_with_the_same_exclusions(folder):
    config, _ = load_agent_config(folder_profile(folder))
    obs = observe_workspace(config)
    assert obs.head == wm.NO_GIT_HEAD and wm.head_label(obs.head) == "not a Git folder"
    files = set(obs.tracked)
    assert {"calc/ops.py", "README.md", "notes/todo.md", "calc/extra.py", ".gitignore"} <= files
    for never in (".env", "data.sqlite3", "node_modules/pkg/index.js", "build/out.txt", "ignored_dir/big.txt"):
        assert never not in files
    reasons = dict(obs.excluded)
    assert "node_modules/" in reasons and "build/" in reasons and ".env" in reasons
    assert obs.untracked == obs.tracked and obs.modified == ()


def test_a_junction_in_a_folder_is_never_followed(folder, tmp_path):
    import _winapi

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside\n", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(folder.repo / "linked"))
    config, _ = load_agent_config(folder_profile(folder))
    obs = observe_workspace(config)
    assert not any(p.startswith("linked") for p in obs.tracked)
    assert dict(obs.excluded)["linked/"] == "symbolic link, junction or other reparse point"


def test_vcs_none_refuses_a_git_working_tree_and_vcs_git_refuses_a_plain_folder(env):
    config, _ = load_agent_config(env.write_profile(**{"workspace": {"exclude": [], "vcs": "none"}}))
    with pytest.raises(AgentWorkspaceRefused) as err:
        observe_workspace(config)
    assert err.value.category == "workspace_is_git"
    _rmtree(env.repo / ".git")
    config, _ = load_agent_config(env.write_profile())
    with pytest.raises(AgentWorkspaceRefused):
        observe_workspace(config)


def test_end_to_end_in_a_plain_folder(folder):
    profile = folder_profile(folder)
    auth = session_auth(profile)
    assert auth["subject"]["vcs"] == "none"
    folder.scenario(
        planner=[{"final_text": plan_reply(modify=["calc/ops.py"], create=["tests/test_sub.py"],
                                            targets=["tests.test_sub"])}],
        implementer=[{"writes": {"calc/ops.py": OPS_SUB, "tests/test_sub.py": TEST_SUB_ONLY},
                      "blocked_writes": [".env", "node_modules/pkg/index.js"]}],
        reviewer=[{"final_text": APPROVE}],
    )
    out = Out()
    run, _ = plan(profile, auth, "ok", out=out)
    assert "HEAD not a Git folder" in out.text
    assert approve_session_by_authorization(run, auth, out=Out(), environ=ENV) == "approve"
    result = run_session(run, out=Out(), environ=ENV)
    assert result["status"] == "verified", result
    for copy in (run / "baseline", run / "workspace"):
        assert not (copy / ".env").exists() and not (copy / "node_modules").exists() and not (copy / "build").exists()
    o = Out()
    assert accept_session(run, ask=answers("accept"), out=o) == "accept"
    assert rd.derive_stage(run) == "accepted_applied_verified"
    assert "Git does not list" not in o.text
    assert (folder.repo / "calc" / "ops.py").read_text(encoding="utf-8") == OPS_SUB
    assert (folder.repo / "tests" / "test_sub.py").is_file()
    assert "WORK IN PROGRESS" in (folder.repo / "README.md").read_text(encoding="utf-8")
    assert (folder.repo / "node_modules" / "pkg" / "index.js").read_text(encoding="utf-8") == "module.exports = 1;\n"
    assert not (folder.repo / ".git").exists()  # AIDO created no Git metadata
    applied = rd.read_json(run / rd.APPLY_FILE)
    assert applied["post_apply_verification"]["repository_consistent_after_verification"] is True


def test_a_file_changed_meanwhile_in_a_plain_folder_is_never_overwritten(folder):
    profile = folder_profile(folder)
    auth = session_auth(profile)
    folder.scenario(planner=[{"final_text": plan_reply(modify=["calc/ops.py"], targets=["tests.test_ops"])}],
                    implementer=[{"writes": {"calc/ops.py": OPS_SUB}}], reviewer=[{"final_text": APPROVE}])
    run, _ = plan(profile, auth, "ok")
    approve_session_by_authorization(run, auth, out=Out(), environ=ENV)
    assert run_session(run, out=Out(), environ=ENV)["status"] == "verified"
    (folder.repo / "calc" / "ops.py").write_text(OPS + "# the human's edit\n", encoding="utf-8", newline="")
    assert accept_session(run, ask=answers("accept"), out=Out()) == "apply_refused"
    assert "the human's edit" in (folder.repo / "calc" / "ops.py").read_text(encoding="utf-8")


def test_init_on_a_plain_folder_writes_vcs_none_and_excludes_generated_dirs(folder, tmp_path):
    _defaults(tmp_path)
    py = folder.repo / ".venv" / "Scripts" / "python.exe"
    py.parent.mkdir(parents=True)
    py.write_bytes(b"MZ")
    (folder.repo / ".venv" / "Lib" / "site-packages" / "pytest").mkdir(parents=True)
    path = wm.ensure_profile(str(folder.repo))
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["workspace"]["vcs"] == "none" and "build/" in data["workspace"]["exclude"]
    assert "dist/" not in data["workspace"]["exclude"]  # only directories that exist

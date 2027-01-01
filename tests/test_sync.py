"""Exercise the host sync job against a disposable Git remote."""

import os
import subprocess
from pathlib import Path

import pytest
from conftest import ProposalVault

SYNC = Path(__file__).resolve().parents[1] / "deploy" / "sync-vault"


def run_sync(checkout: Path, state: Path) -> int:
    """Run the same executable as the timer without user Git configuration."""
    result = subprocess.run(
        [SYNC],
        cwd=checkout,
        check=False,
        env={"PATH": os.environ["PATH"], "STATE_DIRECTORY": str(state)},
        capture_output=True,
        timeout=10,
    )
    assert not result.stdout and not result.stderr
    return result.returncode


def test_fast_forward_and_repeat(proposal_vault: ProposalVault, tmp_path: Path) -> None:
    """Pull an invented change and record success even on an unchanged run."""
    checkout, state, remote, git = proposal_vault
    state.mkdir()
    owner = tmp_path / "owner"
    git(tmp_path, "clone", str(remote), str(owner))
    (owner / "note.md").write_text("new note\n")
    git(owner, "commit", "-am", "Update note")
    git(owner, "push", "origin", "main")
    for _ in range(2):
        assert run_sync(checkout, state) == 0
        assert (state / "last-success").is_file()
        assert git(checkout, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        assert (checkout / "note.md").read_text() == "new note\n"
        (state / "last-success").unlink()


@pytest.mark.parametrize("fetched", [False, True])
def test_force_push_replaces_checked_out_commit(
    proposal_vault: ProposalVault, tmp_path: Path, fetched: bool
) -> None:
    """Follow an amended tip, even if an earlier run stopped after its fetch."""
    _, state, remote, git = proposal_vault
    state.mkdir()
    # A fresh clone has no reflog for origin/main until its first update.
    checkout = tmp_path / "server"
    git(tmp_path, "clone", str(remote), str(checkout))
    owner = tmp_path / "owner"
    git(tmp_path, "clone", str(remote), str(owner))
    (owner / "note.md").write_text("amended note\n")
    git(owner, "commit", "-a", "--amend", "-m", "Amended")
    git(owner, "push", "--force-with-lease", "origin", "main")
    if fetched:
        git(checkout, "fetch")
    assert run_sync(checkout, state) == 0
    assert (state / "last-success").is_file()
    assert git(checkout, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
    assert (checkout / "note.md").read_text() == "amended note\n"


def test_force_push_preserves_local_commit(
    proposal_vault: ProposalVault, tmp_path: Path
) -> None:
    """A rewritten upstream does not discard a commit made in the checkout."""
    checkout, state, remote, git = proposal_vault
    state.mkdir()
    owner = tmp_path / "owner"
    git(tmp_path, "clone", str(remote), str(owner))
    git(owner, "commit", "--amend", "-m", "Amended")
    git(owner, "push", "--force-with-lease", "origin", "main")
    git(checkout, "commit", "--allow-empty", "-m", "local only")
    head = git(checkout, "rev-parse", "HEAD")
    assert run_sync(checkout, state) != 0
    assert not (state / "last-success").exists()
    assert git(checkout, "rev-parse", "HEAD") == head


@pytest.mark.parametrize(
    "problem", ["dirty", "untracked", "ahead", "branch", "upstream", "offline"]
)
def test_failed_sync_preserves_work_and_timestamp(
    proposal_vault: ProposalVault, problem: str
) -> None:
    """A failed pull or unsafe checkout leaves the last success intact."""
    checkout, state, remote, git = proposal_vault
    state.mkdir()
    stamp = state / "last-success"
    stamp.touch()
    os.utime(stamp, (1, 1))
    if problem == "dirty":
        (checkout / "note.md").write_text("private edit")
    elif problem == "untracked":
        (checkout / "private.md").write_text("private note")
    elif problem == "ahead":
        git(checkout, "commit", "--allow-empty", "-m", "local only")
    elif problem == "branch":
        git(checkout, "switch", "-c", "other")
    elif problem == "upstream":
        git(checkout, "branch", "--unset-upstream")
    else:
        remote.rename(remote.with_name("offline"))
    before = git(checkout, "status", "--porcelain", "--branch")
    head = git(checkout, "rev-parse", "HEAD")
    assert run_sync(checkout, state) != 0
    assert stamp.stat().st_mtime == 1
    assert git(checkout, "status", "--porcelain", "--branch") == before
    assert git(checkout, "rev-parse", "HEAD") == head


def test_sync_preserves_ignored_file(
    proposal_vault: ProposalVault, tmp_path: Path
) -> None:
    """An incoming note at the same path does not replace an ignored file."""
    checkout, state, remote, git = proposal_vault
    state.mkdir()
    stamp = state / "last-success"
    stamp.touch()
    os.utime(stamp, (1, 1))
    owner = tmp_path / "owner"
    git(tmp_path, "clone", str(remote), str(owner))
    (owner / "private.md").write_text("incoming note")
    git(owner, "add", "private.md")
    git(owner, "commit", "-m", "Add note")
    git(owner, "push", "origin", "main")
    (checkout / ".git" / "info" / "exclude").write_text("private.md\n")
    (checkout / "private.md").write_text("private note")
    head = git(checkout, "rev-parse", "HEAD")
    assert run_sync(checkout, state) != 0
    assert (checkout / "private.md").read_text() == "private note"
    assert stamp.stat().st_mtime == 1
    assert git(checkout, "rev-parse", "HEAD") == head

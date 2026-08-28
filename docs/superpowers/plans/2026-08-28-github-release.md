# Public GitHub Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish the verified hold-to-click Windows autoclicker as a public GitHub repository with clear English documentation and a downloadable release executable.

**Architecture:** Keep source, tests, and build instructions on the `main` branch. Keep generated output ignored and distribute the verified Windows executable as a GitHub Release asset. Use the repository description and README introduction to make the hold-to-repeat interaction and personal League of Legends motivation immediately clear.

**Tech Stack:** Python 3, Tkinter, Windows hooks and SendInput, unittest, PyInstaller, Git, GitHub CLI

---

### Task 1: Write the English project documentation

**Files:**
- Delete: `README.txt`
- Create: `README.md`
- Create: `RELEASE_NOTES.md`
- Modify: `tests/test_selftest.py`
- Modify: `docs/superpowers/plans/2026-08-27-autoclicker-reliability.md`

- [ ] **Step 1: Replace the Russian text README with an English Markdown README**

Lead with “Hold to repeat. Release to stop.” Explain that the project is not a
toggle autoclicker, describe the author's League of Legends motivation as a
personal experience, list supported controls, and preserve accurate build,
testing, and limitation details from the existing README. State that users must
follow applicable game rules, the program does not bypass anti-cheat, and account
safety is not guaranteed.

- [ ] **Step 2: Check Markdown content and repository diff**

Update `tests/test_selftest.py::test_readme_documents_the_verified_public_contract`
to open `README.md` and assert the English public contract: START/STOP,
hold-to-repeat, release-to-stop, configuration and log filenames, no F6,
anti-cheat limitation, manual probe, and mandatory Windows integration variable.
Add English `RELEASE_NOTES.md` for `v1.0.0`. Replace the two personal absolute
paths in the older reliability plan with `<project-root>` placeholders.

Run:
`python -m unittest tests.test_selftest.DiagnosticSafetyTests.test_readme_documents_the_verified_public_contract -v`
and `git diff --check`.

Expected: the contract test passes and there are no whitespace errors.

- [ ] **Step 3: Commit the documentation**

```powershell
git add -- README.txt README.md RELEASE_NOTES.md tests/test_selftest.py docs/superpowers/plans/2026-08-27-autoclicker-reliability.md
git commit -m "docs: explain hold-to-click behavior"
```

### Task 2: Preflight the destination and verify the final development tree

**Files:**
- Verify: `auto_clicker.py`, `tests/`, `AutoClicker.spec`

- [ ] **Step 1: Confirm the public destination is unused**

Query `DeepDlueIV/hold-to-click-autoclicker`. Expected: repository not found.
Stop if an unexpected repository already exists.

- [ ] **Step 2: Run the complete test suite**

Run: `python -m unittest discover -s tests -v`

Expected: all tests pass.

- [ ] **Step 3: Run mandatory Windows integration tests**

```powershell
$env:AUTOCLICKER_REQUIRE_WINDOWS_INTEGRATION = "1"
python -m unittest tests.test_windows_integration -v
Remove-Item Env:AUTOCLICKER_REQUIRE_WINDOWS_INTEGRATION
```

Expected: all Windows integration tests pass without skips.

- [ ] **Step 4: Verify the source self-test**

Run `python auto_clicker.py --selftest`.

Expected: the process returns code 0.

### Task 3: Integrate and create the clean public history

**Files:**
- Merge: `codex/fix-strict-hold` into `main`

- [ ] **Step 1: Confirm both worktrees are clean and the merge base is correct**

Run `git status --short --branch`, `git worktree list`, and `git merge-base`.

- [ ] **Step 2: Fast-forward `main`**

Run from the main worktree: `git merge --ff-only codex/fix-strict-hold`.

- [ ] **Step 3: Re-run the full unit suite on the merged `main`**

Run: `python -m unittest discover -s tests -v`

Expected: all tests pass.

- [ ] **Step 4: Preserve the detailed local history**

Create unpushed branch `local/full-history-before-public` at the merged `main`.
It must never be included in a broad `git push --all` or `git push --mirror`.

- [ ] **Step 5: Create a clean public root commit**

Create a root commit from the merged tree with no parent, author and committer
set to `DeepDlueIV` and the account's API-derived GitHub `noreply` email, and
message `feat: release hold-to-click autoclicker`. Move local `main` to this
commit; the worktree remains unchanged because the tree is identical.

- [ ] **Step 6: Scan the exact public history and create the tag**

Enumerate every path and blob reachable from the new `main`. Search filenames
and contents for credential markers, private keys, local absolute paths,
generated configuration, generated build output, and logs without printing
candidate secret values. Verify every author/committer email is the expected
GitHub `noreply` address. Any finding blocks publication until removed and a
clean re-scan passes. Create lightweight tag `v1.0.0` only after the clean scan.

- [ ] **Step 7: Verify the exact tagged commit and create a clean build**

From `v1.0.0`, run the full unit suite, mandatory Windows integration suite,
source self-test, and a clean PyInstaller build. Run packaged `--selftest` and
record the executable SHA-256. Do not change tracked files after tagging.

### Task 4: Publish and verify GitHub

**Files:**
- Publish: local `main`
- Upload: `dist/AutoClicker.exe`

- [ ] **Step 1: Create the public repository and push `main` plus `v1.0.0`**

Create `DeepDlueIV/hold-to-click-autoclicker` with the approved English
description, add it as `origin`, and push only `main` plus lightweight tag
`v1.0.0`:

> Hold-to-click Windows autoclicker: hold a key or mouse button to repeat,
> release to stop. Built after missed League of Legends inputs from limited
> buffering and unstable connections.

Use `gh repo create DeepDlueIV/hold-to-click-autoclicker --public --source . --remote origin --description <approved-description> --push`, followed by
`git push origin refs/tags/v1.0.0`. Never use `--all` or `--mirror`.

- [ ] **Step 2: Create release `v1.0.0` and upload the executable**

Load `RELEASE_NOTES.md`, append the verified SHA-256 in memory, and run
`gh release create v1.0.0 dist/AutoClicker.exe#AutoClicker.exe --title "Hold-to-Click AutoClicker v1.0.0" --notes <final-release-notes>`.
The notes must repeat the hold-to-click interaction and League of Legends
motivation. Upload the exact locally hashed executable.

- [ ] **Step 3: Verify public metadata from GitHub**

Read back repository visibility, description, default branch, release tag, and
asset name/size. Confirm the remote main commit matches local `HEAD`. Download
the public release asset into a new temporary directory and verify its SHA-256
matches the local artifact before deleting the temporary copy.

- [ ] **Step 4: Preserve the worktree until public verification is complete**

Only after GitHub verification succeeds, remove the completed temporary worktree
and delete its local feature branch.

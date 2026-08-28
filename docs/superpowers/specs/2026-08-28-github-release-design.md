# Public GitHub Release Design

## Goal

Publish the verified Windows autoclicker as a public GitHub repository named
`DeepDlueIV/hold-to-click-autoclicker`, with source code on `main` and the built
`AutoClicker.exe` attached to release `v1.0.0`.

## Positioning

The first message readers see must explain the defining interaction:

> Hold an enabled key or mouse button to repeat it. Release it to stop.

The project is explicitly not a toggle autoclicker where one press starts
continuous input and another press stops it.

The motivation section will describe the author's personal experience with
missed League of Legends inputs, limited input buffering, and unreliable network
conditions. It will explain that existing autoclickers did not provide the
desired hold-to-repeat interaction. It must not claim affiliation with Riot Games
or guaranteed compatibility with League of Legends. The limitations must tell
users to follow the rules of any game they use it with, state that the project
does not bypass anti-cheat, and make no promise against account penalties.

## Repository Contents

- English `README.md` with the interaction model, motivation, features, usage,
  build/test instructions, and limitations.
- Application source, PyInstaller specification, automated tests, and design
  documents.
- No generated build directory, user configuration, or logs in Git history.
- `AutoClicker.exe` distributed as a GitHub Release asset rather than committed
  to the repository.

## Publication Checks

Before publishing:

1. Confirm the destination repository does not already exist. Stop rather than
   modifying unexpected existing content.
2. Merge the verified feature branch into local `main`.
3. Remove private local paths and generated data from the final tree. Preserve
   the detailed development history under an unpushed local backup ref, then
   create the public `main` as one clean root commit using the authenticated
   GitHub account's `noreply` identity. This publishes every current project file
   without exposing obsolete files, deleted data, or personal commit emails from
   development history.
4. Scan the complete history reachable from the new public `main` for credentials,
   generated user data, local absolute paths, generated build output, logs, and
   unexpected author, committer, or tagger identities. Any credential, user data,
   log, build artifact, personal path, or non-`noreply` email blocks publication
   until removed and a clean re-scan passes.
5. Run the full unit suite, mandatory Windows integration suite, source
   self-test, clean PyInstaller build, and packaged self-test from the exact
   final commit tagged `v1.0.0`. Record the executable SHA-256 and upload that
   exact file.
6. Create the public repository, push `main` and the lightweight tag, create release `v1.0.0`,
   and upload the verified executable.
7. Read the public repository and release metadata back from GitHub to verify the
   description, visibility, default branch, and tag. Download the public release
   asset and confirm that its SHA-256 matches the local verified artifact.

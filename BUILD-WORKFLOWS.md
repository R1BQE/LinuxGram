# Build workflows

LinuxGram uses special commit-message markers to start expensive GitHub Actions
workflows on demand. Ordinary pushes to `master` or `main` do not start these
build jobs.

## Commit markers

| Commit message contains | Workflow started | What it does |
| --- | --- | --- |
| `[ci:tests]` | CI | Runs the toolkit-free Python tests and validates Flatpak manifests. |
| `[ci:flatpak]` | Flatpak Release | Builds Flatpak distributions for x86_64 and aarch64, merges and signs the OSTree repository, then publishes it to GitHub Pages. |
| `[ci:all]` | Both workflows | Runs CI tests and the complete Flatpak build/publication. |

The marker must appear in the **HEAD commit message** of the push. To avoid
ambiguity, create and push a single trigger commit at a time.

## Trigger-file procedure

The file `.github/ci-trigger.txt` exists so every trigger request can be a
real commit without changing application code. For each requested run:

1. Update `.github/ci-trigger.txt` (increment `sequence` and set `mode` to
   `tests`, `flatpak`, or `all`).
2. Commit that change with one of the exact markers above in the commit message.
3. Push the commit to `master`.

Examples:

- `Run CI tests [ci:tests]`
- `Build and publish Flatpak [ci:flatpak]`
- `Run all checks and builds [ci:all]`

A normal source or documentation commit without one of these markers does not
start the expensive push workflows.

## Other triggers

- Pull requests targeting `master` or `main` run CI automatically.
- Both workflows retain `workflow_dispatch` for manual runs.
- Pushing a version tag matching `v*` starts the Flatpak release workflow,
  which also attaches the built distributions to the GitHub Release.

## Build order

When only Python tests and manifest validation are needed, use `[ci:tests]`.
When verifying packaging, signing, or GitHub Pages publication, use
`[ci:flatpak]`.
Use `[ci:all]` when both are required. The Flatpak workflow builds both
architectures before the Pages deployment job can run.

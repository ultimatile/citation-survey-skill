# CLAUDE.md

Rules for Claude Code when editing this repository.
The repository ships one skill: `SKILL.md`, which an agent executes, and `scripts/citation_survey.py`, which `SKILL.md` tells the agent to run.

## Tests

```bash
uv run python -m unittest discover -s tests
```

The tests replace `httpx` with a fake module, so they need no dependencies and send no requests.

## Lint and format

`.pre-commit-config.yaml` runs `ruff check --fix` and `ruff format` on each commit, once the hook is installed in the clone:

```bash
pre-commit install
```

To run both on every file without committing:

```bash
pre-commit run --all-files
```

## Commit messages

Commit messages and PR titles follow Conventional Commits.
A PR lands by squash merge, so its title becomes the commit message on `main`.
Use no scope for the skill itself: the repository holds only one.

Choose the type by what the change touches:

- `SKILL.md`: `feat` when the diff only adds lines, `fix` when it removes or replaces any. Never `docs`, because the agent executes this file, and never `refactor`, because no test shows that reworded instructions leave the agent's behavior unchanged.
- `scripts/`: `feat` for a new capability, `fix` for corrected behavior, `refactor` for restructuring that leaves behavior unchanged.
- `README.md` and `CLAUDE.md`: `docs`.
- `tests/`: `test`.
- `.claude-plugin/marketplace.json`, `.pre-commit-config.yaml`, `ruff.toml`, `.gitignore`: `chore`.
- Formatter output only, in any file: `style`.

When a change touches several of these, take the type from the first that applies:

1. `scripts/`, if its behavior changes
2. `SKILL.md`
3. `scripts/`, if it is only restructured
4. the surface the change is mainly about

## Version

The version is `metadata.version` in `.claude-plugin/marketplace.json`.
Its form is `YYYY.M.N`: the year and month of the bump, the month without a leading zero, and a number that starts at 1 each month.

A PR that changes `SKILL.md` or the behavior of `scripts/` also sets the next version.
Other PRs leave the version alone.

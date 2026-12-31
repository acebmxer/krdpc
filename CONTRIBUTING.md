# Contributing to krdpc

Thanks for helping. A few rules keep pull requests easy to merge.

## Reporting a bug or asking for a feature

Open an issue and pick **Bug report** or **Feature request**. Fill in the
version and logs sections; they are usually what a fix depends on.

## Open pull requests against `dev`, not `main`

All work lands on `dev` first. `main` only receives `dev` when a release is
cut, and after that `dev` is moved forward to match `main` automatically. A
pull request merged straight into `main` breaks that step, so it will be
retargeted to `dev` before it is merged.

When you open the pull request, set **base** to `dev`. If you already opened
it against `main`, click **Edit** next to the title and change the base branch.

Start your branch from the current `dev`:

```bash
git fetch origin
git switch -c my-fix origin/dev
```

Code on `dev` can differ a lot from `main`. Check that what you are fixing
still looks the same on `dev`.

## Development setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Run it with `.venv/bin/krdpc`. The tests draw the windows without a screen, so
they need no display.

## Before you open it

```bash
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m pytest
```

CI runs the same checks, and also ShellCheck and shfmt on the shell scripts and a
security scan of the files (`.github/workflows/ci.yml`).

- Add a test for a bug fix that fails without the fix.
- Add user-facing changes to the **Unreleased** section of
  [CHANGELOG.md](CHANGELOG.md), in the style of the entries already there.
- Keep one change per pull request. If a fix closes an issue, write
  `Fixes #<number>` in the description.
- Update the documentation in the same pull request as the code.
- Repository plumbing (CI config, issue templates, editor settings) gets no
  changelog entry.
- Never commit real connection details. Use made-up names, addresses and
  usernames in tests, fixtures and screenshots.

## Commit messages

[Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`,
`docs:`, `test:`, `refactor:`, `chore:`.

## Branches and releases

Work happens on `dev` and reaches `main` through a pull request. The changelog
version section is part of the branch the pull request carries. The release is
made by the **Release** workflow (`.github/workflows/release.yml`); nobody tags by
hand. After each merge, the **Sync dev** workflow (`.github/workflows/sync-dev.yml`)
moves `dev` up to `main`, so GitHub's merge commit does not leave `dev` behind.

The version is kept in one place, `src/krdpc/__init__.py`; `scripts/package_version.sh`
prints it and every package recipe takes it from there.

- **Beta.** On GitHub: Actions, **Release**, **Run workflow**, branch `dev`. The
  title is required and must be the exact tag, `v<version>-beta.<n>` (n is one above
  the last beta of that version); with any other title the run stops before it builds
  and says which one it wants. It builds the `.rpm`, `.deb` and Arch package, installs
  each in a clean Fedora, Debian, Ubuntu and Arch container and checks krdpc starts,
  then publishes a pre-release with the files and the changelog's `[Unreleased]` notes.
- **Stable.** Bump the version and move `[Unreleased]` into a dated section on `dev`,
  open the pull request into `main` and merge it. The workflow then makes a **draft**
  release `v<version>` with the signed files attached and that changelog section as its
  notes. Read it and publish it; publishing creates the tag. Without a dated section for
  the version nothing is released, and it stops if the version is already tagged.

To build and test the packages yourself (needs podman or docker):

```bash
scripts/build_package.sh rpm out      # or deb, or arch; add a number for a beta
scripts/smoke_test.sh fedora out      # or debian, ubuntu, arch
```

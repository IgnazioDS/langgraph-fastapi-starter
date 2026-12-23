# Releasing

Versions are bumped by hand. Pushing a tag builds the package and publishes the GitHub
release.

## Release checklist

1. Set the version in `app/__init__.py`. `pyproject.toml` reads it from there.
2. Add a `## X.Y.Z - YYYY-MM-DD` section to `CHANGELOG.md`. It becomes the release notes, so
   put upgrade steps and breaking changes in it.
3. Run `make check`, and confirm `README.md` and the docs match the current behavior.
4. Merge the change into `main` and wait for CI to pass there.
5. Tag that commit and push only the tag:

```bash
git switch main
git pull --ff-only
git tag -a vX.Y.Z -m "vX.Y.Z"
git push origin vX.Y.Z
```

## What happens on tag push

The `Release` workflow:

- stops if the tag does not match `app/__init__.py`, or the changelog has no section for it
- builds the source distribution and wheel
- creates the GitHub release with the changelog section as its notes, and attaches both files

## Choosing a version

- patch: bug fixes, documentation, and maintenance that need no action from users
- minor: new capabilities, and before 1.0 also breaking changes
- major: breaking API, schema, or setup changes after 1.0

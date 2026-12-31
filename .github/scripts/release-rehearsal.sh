#!/usr/bin/env bash
# Runs the release steps in a throwaway clone: bump the version, update uv.lock,
# commit, tag, and build. Nothing is pushed or published.
set -euo pipefail

repo="$(git rev-parse --show-toplevel)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

git clone --quiet "$repo" "$work/clone"
cd "$work/clone"
# semantic-release only releases from a branch named main.
git checkout --quiet -B main "$(git -C "$repo" rev-parse HEAD)"
git config user.name rehearsal
git config user.email rehearsal@example.invalid
git remote set-url origin https://github.com/kmbhm1/supabase-pydantic.git
git commit --quiet --allow-empty -m 'fix: rehearse a release'

uvx --from 'python-semantic-release==9.8.5' semantic-release version --no-push --no-vcs-release

version="$(uv version --short)"
git show --stat --format='release commit: %s' HEAD
for file in pyproject.toml uv.lock CHANGELOG.md; do
    git diff --quiet HEAD~1 HEAD -- "$file" && { echo "release commit did not update $file" >&2; exit 1; }
done
uv lock --check
uv build --quiet --out-dir "$work/dist"
ls "$work/dist/supabase_pydantic-$version-py3-none-any.whl" "$work/dist/supabase_pydantic-$version.tar.gz"
echo "rehearsal OK: would release $version"

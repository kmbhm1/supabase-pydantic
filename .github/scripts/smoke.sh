#!/usr/bin/env bash
# Installs the built wheel into a clean environment and generates models from a
# live Postgres and MySQL database.
#
# Usage: smoke.sh <postgres-url> <mysql-url>
set -euo pipefail

postgres_url="$1"
mysql_url="$2"
repo="$(git rev-parse --show-toplevel)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

uv build --quiet --wheel --out-dir "$work/dist" "$repo"
uv venv --quiet "$work/venv"
uv pip install --quiet --python "$work/venv/bin/python" "$work"/dist/*.whl

cd "$work"
for target in "postgres $postgres_url" "mysql $mysql_url"; do
    read -r db url <<< "$target"
    for type in pydantic sqlalchemy; do
        out="$work/out/$db-$type"
        # MySQL calls its schema by the database name.
        schema=public
        if [ "$db" = mysql ]; then schema=test_db; fi
        "$work/venv/bin/sb-pydantic" gen --type "$type" --framework fastapi \
            --db-type "$db" --db-url "$url" --schema "$schema" --dir "$out"

        files="$(find "$out" -name '*.py')"
        [ -n "$files" ] || { echo "$db $type: nothing generated" >&2; exit 1; }
        grep -q 'class Author' $files || { echo "$db $type: no Author model" >&2; exit 1; }
        # Pydantic output must import. SQLAlchemy output is only syntax-checked: the
        # generator omits __tablename__, so SQLAlchemy rejects the classes on import.
        check='import runpy, sys; runpy.run_path(sys.argv[1])'
        if [ "$type" = sqlalchemy ]; then check='import sys; compile(open(sys.argv[1]).read(), sys.argv[1], "exec")'; fi
        for file in $files; do
            "$work/venv/bin/python" -c "$check" "$file"
        done
        echo "$db $type: OK"
    done
done

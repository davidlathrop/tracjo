#!/bin/sh
# Run a reference Trac 1.6 instance from the original sources, for
# side-by-side comparison with Tracjo while porting.
#
#   scripts/reference-trac.sh            # create it if needed, then serve on :8001
#   scripts/reference-trac.sh admin ...  # run trac-admin on the reference environment
#
# Log in as "admin" / "admin". Everything lives in .reference/ (git-ignored);
# the Trac source tree is used read-only.
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
REF="$ROOT/.reference"
TRAC_SRC=${TRAC_SRC:-"$ROOT/../Trac-1.6"}
PORT=${PORT:-8001}
PY="$REF/venv/bin/python"

export PYTHONPATH="$TRAC_SRC"
export PYTHONDONTWRITEBYTECODE=1

if [ ! -x "$PY" ]; then
    uv venv --quiet --python 3.12 "$REF/venv"
    uv pip install --quiet --python "$PY" \
        "jinja2>=2.9.3" "setuptools<81" pygments docutils textile babel
fi

if [ ! -d "$REF/env" ]; then
    "$PY" -m trac.admin.console "$REF/env" initenv "Reference Trac" sqlite:db/trac.db
    "$PY" -m trac.admin.console "$REF/env" permission add admin TRAC_ADMIN
    "$PY" "$TRAC_SRC/contrib/htpasswd.py" -c -b "$REF/htpasswd" admin admin
fi

if [ "${1:-}" = "admin" ]; then
    shift
    exec "$PY" -m trac.admin.console "$REF/env" "$@"
fi

echo "Reference Trac 1.6: http://127.0.0.1:$PORT/ (admin / admin)"
exec "$PY" -m trac.web.standalone --port "$PORT" --hostname 127.0.0.1 \
    --single-env --basic-auth="*,$REF/htpasswd,Reference Trac" "$REF/env"

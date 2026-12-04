#!/bin/sh
# Guardrail G6: no push unless all tests pass and the latest dq_report has no BLOCK.
# Installed as .git/hooks/pre-push by: sh scripts/pre_push_check.sh --install
set -e
ROOT="$(git rev-parse --show-toplevel)"
if [ "$1" = "--install" ]; then
  printf '#!/bin/sh\nexec sh "%s/scripts/pre_push_check.sh"\n' "$ROOT" > "$ROOT/.git/hooks/pre-push"
  chmod +x "$ROOT/.git/hooks/pre-push"; echo "pre-push hook installed"; exit 0
fi
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY=python
echo "G6: running tests"
"$PY" -m pytest -q "$ROOT/tests" || { echo "G6: tests failed, push stopped"; exit 1; }
DQ="$ROOT/data/joined/dq_report.csv"
if [ -f "$DQ" ] && grep -q ",BLOCK,BLOCK," "$DQ"; then
  echo "G6: BLOCK in $DQ, push stopped"; grep ",BLOCK,BLOCK," "$DQ"; exit 1
fi
echo "G6: OK"

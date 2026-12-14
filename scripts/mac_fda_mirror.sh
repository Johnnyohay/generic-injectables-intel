#!/bin/zsh
# Once a day on the owner's Mac (launchd: ~/Library/LaunchAgents/com.genericinjectables.fdamirror.plist).
# Downloads the FDA zip files (fda.gov refuses GitHub runners) and uploads them to the release "fda-mirror".
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
cd "$(dirname "$0")/.." || exit 1
echo "== $(date '+%F %T') mirror start"
for try in 1 2 3; do
  .venv/bin/python -m engine.mirror push && { echo "== done"; exit 0; }
  echo "try $try failed"; sleep 300
done
exit 1

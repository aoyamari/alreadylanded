#!/bin/bash
# install.sh SPRITE OWNER/REPO CONNECTOR_ID LEDGER_ISSUE : the proxy and the promise agent, as two services on one Sprite.
set -euo pipefail
cd "$(dirname "$0")"
[ $# -eq 4 ] || { sed -n 2p "$0"; exit 1; }
SPRITE=$1 REPO=$2 CONNECTOR=$3 LEDGER=$4 TMP=$(mktemp -d)
tar czf "$TMP/al.tgz" alreadylanded agent
printf '{"github_issue": {"settle_s": 15, "ledger_issue": %d}}\n' "$LEDGER" > "$TMP/al.json"
fly sprites file push -s "$SPRITE" "$TMP/al.tgz" /tmp/al.tgz
fly sprites file push -s "$SPRITE" "$TMP/al.json" /home/sprite/alreadylanded.json
fly sprites exec -s "$SPRITE" -- bash -c 'mkdir -p ~/al && tar xzf /tmp/al.tgz -C ~/al'
COMMON="PYTHONPATH=/home/sprite/al HOME=/home/sprite PYTHONUNBUFFERED=1"
fly sprites services register "$SPRITE" alreadylanded --restart always -- env $COMMON python3 -m alreadylanded.proxy
fly sprites services register "$SPRITE" http --port 8080 --protocol http --restart always -- \
  env $COMMON REPO="$REPO" ISSUES_PATH="/v1/gateway/custom_api/$CONNECTOR/repos/$REPO/issues" python3 -m agent.app
fly sprites url "$SPRITE"

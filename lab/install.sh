#!/bin/bash
# install.sh SPRITE : copy the code and run the proxy as a service.
set -e
cd "$(dirname "$0")/.."
tar czf /tmp/al.tgz alreadylanded agent lab/client.py
fly sprites file push -s "$1" /tmp/al.tgz /tmp/al.tgz >/dev/null
fly sprites exec -s "$1" -- bash -c 'mkdir -p ~/al ~/state && tar xzf /tmp/al.tgz -C ~/al && ls ~/al'
fly sprites services register "$1" alreadylanded --restart always -- env PYTHONPATH=/home/sprite/al HOME=/home/sprite PYTHONUNBUFFERED=1 python3 -m alreadylanded.proxy | tail -1
fly sprites config update "$1" --idle-timeout 10s | tail -1

#!/usr/bin/env bash
# Runs ON the host: the last Caddy log lines that matter.  host-run.sh caddy-log.sh
docker logs caddy --since 30m 2>&1 | grep -vE '"level":"debug"' | tail -25 | cut -c1-330
echo "== listening"; ss -ltnp | grep -E ':(80|443) ' | awk '{print "  " $4}'

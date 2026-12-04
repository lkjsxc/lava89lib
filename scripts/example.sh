#!/bin/sh
set -eu
cd "$(dirname "$0")/../example"
npm ci --no-audit --no-fund
exec npm start

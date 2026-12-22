#!/bin/sh
set -eu

export HOST=0.0.0.0
export PORT=8000

exec mcp-server-fetch --transport streamable-http

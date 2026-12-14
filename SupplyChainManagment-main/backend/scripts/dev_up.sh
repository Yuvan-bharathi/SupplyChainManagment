#!/usr/bin/env bash
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
LOGS_DIR="$REPO_ROOT/logs"
mkdir -p "$LOGS_DIR"

echo "Starting Agent API (8100)..."
(cd "$REPO_ROOT/backend/agent" && "$REPO_ROOT/backend/.venv-agent/bin/python" -m uvicorn src.api:app --host 127.0.0.1 --port 8100 >"$LOGS_DIR/agent_api.log" 2>&1 &)

echo "Starting Agent Poller, Orchestrator, Workers..."
(cd "$REPO_ROOT/backend/agent" && "$REPO_ROOT/backend/.venv-agent/bin/python" -m src.main >"$LOGS_DIR/agent_poller.log" 2>&1 &)
(cd "$REPO_ROOT/backend/agent" && "$REPO_ROOT/backend/.venv-agent/bin/python" -m src.main orchestrate >"$LOGS_DIR/agent_orchestrator.log" 2>&1 &)
(cd "$REPO_ROOT/backend/agent" && "$REPO_ROOT/backend/.venv-agent/bin/python" -m src.main workers >"$LOGS_DIR/agent_workers.log" 2>&1 &)

echo "Starting BFF (8000)..."
(cd "$REPO_ROOT/backend" && "$REPO_ROOT/backend/.venv/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 >"$LOGS_DIR/bff.log" 2>&1 &)

echo "Starting Frontend (5173)..."
(cd "$REPO_ROOT/frontend" && npm run dev >"$LOGS_DIR/frontend.log" 2>&1 &)

echo "Started. Logs in $LOGS_DIR"

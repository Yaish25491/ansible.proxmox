#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"
TEMPLATE="${SCRIPT_DIR}/integration_config.yml.tpl"
OUTPUT="${SCRIPT_DIR}/integration_config.yml"

: "${PROXMOX_HOST:?PROXMOX_HOST must be set}"

if [[ -n "${PROXMOX_USER_ROOT:-}" || -n "${PROXMOX_PASSWORD:-}" ]]; then
    if [[ -z "${PROXMOX_USER_ROOT:-}" || -z "${PROXMOX_PASSWORD:-}" ]]; then
        echo "Set both PROXMOX_USER_ROOT and PROXMOX_PASSWORD for password authentication." >&2
        exit 1
    fi
fi

if [[ -n "${PROXMOX_USER:-}" || -n "${PROXMOX_TOKEN_ID:-}" || -n "${PROXMOX_TOKEN_SECRET:-}" ]]; then
    if [[ -z "${PROXMOX_USER:-}" || -z "${PROXMOX_TOKEN_ID:-}" || -z "${PROXMOX_TOKEN_SECRET:-}" ]]; then
        echo "Set PROXMOX_USER, PROXMOX_TOKEN_ID, and PROXMOX_TOKEN_SECRET for token authentication." >&2
        exit 1
    fi
fi

if [[ -z "${PROXMOX_PASSWORD:-}" && -z "${PROXMOX_TOKEN_ID:-}" ]]; then
    echo "Set root password credentials, token credentials, or both." >&2
    exit 1
fi

export PROXMOX_PORT="${PROXMOX_PORT:-8006}"
export PROXMOX_CA_PATH="${PROXMOX_CA_PATH:-}"
export PROXMOX_USER="${PROXMOX_USER:-}"
export PROXMOX_USER_ROOT="${PROXMOX_USER_ROOT:-}"
export PROXMOX_PASSWORD="${PROXMOX_PASSWORD:-}"
export PROXMOX_TOKEN_ID="${PROXMOX_TOKEN_ID:-}"
export PROXMOX_TOKEN_SECRET="${PROXMOX_TOKEN_SECRET:-}"
export PROXMOX_VALIDATE_CERTS="${PROXMOX_VALIDATE_CERTS:-true}"

python3 - "${TEMPLATE}" "${OUTPUT}" <<'PY'
import json
import os
from pathlib import Path
import re
import sys

variables = (
    "PROXMOX_HOST",
    "PROXMOX_PORT",
    "PROXMOX_CA_PATH",
    "PROXMOX_USER",
    "PROXMOX_USER_ROOT",
    "PROXMOX_PASSWORD",
    "PROXMOX_TOKEN_ID",
    "PROXMOX_TOKEN_SECRET",
)

template = Path(sys.argv[1]).read_text(encoding="utf-8")
values = {variable: json.dumps(os.environ[variable]) for variable in variables}
values["PROXMOX_VALIDATE_CERTS"] = "true" if os.environ["PROXMOX_VALIDATE_CERTS"].lower() in ("1", "true", "yes", "on") else "false"
template = re.sub(r"\$\{([A-Z_]+)\}", lambda match: values[match.group(1)], template)
Path(sys.argv[2]).write_text(template, encoding="utf-8")
PY

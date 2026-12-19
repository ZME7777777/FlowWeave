#!/usr/bin/env bash

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/verify-windows-wsl-deploy.sh --config <local-control-config>

Runs a read-only deployment preflight from a non-Windows development machine.
The Git-ignored control config must define:

  TALOS_WINDOWS_SSH_TARGET
  TALOS_WSL_REPO_PATH
  TALOS_WSL_DEPLOY_CONFIG
EOF
}

config_file=""
while (($#)); do
  case "$1" in
    --config)
      (($# >= 2)) || { echo "--config requires a file path" >&2; exit 2; }
      config_file="$2"
      shift 2
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

[[ -n "$config_file" && -f "$config_file" && ! -L "$config_file" ]] || {
  echo "A regular local control config is required" >&2
  exit 1
}

read_config_value() {
  local key="$1"
  local legacy_key="${1/TALOS_/FLOWWEAVE_}"
  awk -F= -v key="$key" -v legacy="$legacy_key" '$1 == key { value = substr($0, length(key) + 2); sub(/\r$/, "", value); found = 1 } $1 == legacy { fallback = substr($0, length(legacy) + 2); sub(/\r$/, "", fallback) } END { if (found) print value; else print fallback }' "$config_file"
}

ssh_target="$(read_config_value TALOS_WINDOWS_SSH_TARGET)"
wsl_repo_path="$(read_config_value TALOS_WSL_REPO_PATH)"
wsl_deploy_config="$(read_config_value TALOS_WSL_DEPLOY_CONFIG)"

[[ "$ssh_target" =~ ^[A-Za-z0-9_.@:-]+$ ]] || {
  echo "TALOS_WINDOWS_SSH_TARGET is invalid" >&2
  exit 1
}
[[ "$wsl_repo_path" == /* && "$wsl_deploy_config" != /* && "$wsl_deploy_config" != *".."* ]] || {
  echo "WSL repository or deployment config path is invalid" >&2
  exit 1
}

ssh -o BatchMode=yes -o ConnectTimeout=10 "$ssh_target" \
  wsl.exe -e bash -s -- "$wsl_repo_path" "$wsl_deploy_config" <<'REMOTE_SCRIPT'
set -euo pipefail

repo_root="$1"
deploy_config="$2"
cd "$repo_root"

git rev-parse --is-inside-work-tree >/dev/null
[[ -f "$deploy_config" && ! -L "$deploy_config" ]] || {
  echo "WSL deployment config is missing or unsafe" >&2
  exit 1
}
[[ "$repo_root" != /mnt/* ]] || {
  echo "WSL repository must be in the Linux filesystem, not a Windows-mounted path" >&2
  exit 1
}

[[ "$(git config --get core.autocrlf || true)" == "false" ]] || {
  echo "WSL repository must set core.autocrlf=false" >&2
  exit 1
}
[[ "$(git config --get core.eol || true)" == "lf" ]] || {
  echo "WSL repository must set core.eol=lf" >&2
  exit 1
}
if [[ -n "$(git status --porcelain)" ]]; then
  echo "WSL worktree has uncommitted changes; deployment is blocked" >&2
  exit 3
fi

printf 'Windows WSL native-worktree deployment preflight passed: branch=%s commit=%s\n' \
  "$(git branch --show-current)" "$(git rev-parse --short HEAD)"
REMOTE_SCRIPT

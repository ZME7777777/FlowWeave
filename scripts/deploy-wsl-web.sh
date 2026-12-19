#!/usr/bin/env bash

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/deploy-wsl-web.sh --config <local-config>

Run this script inside the Windows development host's WSL distribution as
root. It builds the current Git worktree's Web image, keeps one timestamped
rollback tag, and recreates only the Web Compose service. The config file is
Git-ignored and must define:

  TALOS_WSL_CONFIG_DIR
  TALOS_WSL_WEB_IMAGE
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
  echo "A regular local config file is required" >&2
  exit 1
}

read_config_value() {
  local key="$1"
  local legacy_key="${1/TALOS_/FLOWWEAVE_}"
  awk -F= -v key="$key" -v legacy="$legacy_key" '$1 == key { value = substr($0, length(key) + 2); sub(/\r$/, "", value); found = 1 } $1 == legacy { fallback = substr($0, length(legacy) + 2); sub(/\r$/, "", fallback) } END { if (found) print value; else print fallback }' "$config_file"
}

runtime_config_dir="$(read_config_value TALOS_WSL_CONFIG_DIR)"
web_image="$(read_config_value TALOS_WSL_WEB_IMAGE)"
[[ "$runtime_config_dir" == /* ]] || { echo "TALOS_WSL_CONFIG_DIR must be absolute" >&2; exit 1; }
[[ -n "$web_image" ]] || { echo "TALOS_WSL_WEB_IMAGE is required" >&2; exit 1; }
[[ $EUID -eq 0 ]] || { echo "Run this script as root inside WSL" >&2; exit 1; }

repo_root="${TALOS_REPO_ROOT:-${FLOWWEAVE_REPO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)}}"
[[ -d "$repo_root/apps/web" ]] || { echo "Talos source root is invalid" >&2; exit 1; }
compose_file="$runtime_config_dir/docker-compose.yaml"
runtime_env_file="$runtime_config_dir/.env"
[[ -f "$compose_file" && -f "$runtime_env_file" ]] || {
  echo "Protected Compose configuration is incomplete" >&2
  exit 1
}

docker compose --env-file "$runtime_env_file" -f "$compose_file" config --quiet
docker image inspect "$web_image" >/dev/null

rollback_tag="${web_image%:*}:rollback-$(date -u +%Y%m%dT%H%M%SZ)"
docker tag "$web_image" "$rollback_tag"

read_env_value() {
  local key="$1"
  awk -F= -v key="$key" '$1 == key { value = substr($0, length(key) + 2); sub(/\r$/, "", value); print value; exit }' "$runtime_env_file"
}

build_args=()
for key in VITE_BASE_PATH VITE_API_BASE_URL; do
  value="$(read_env_value "$key")"
  [[ -z "$value" ]] || build_args+=(--build-arg "$key=$value")
done

cd "$repo_root"
docker build --no-cache --tag "$web_image" --file apps/web/Dockerfile "${build_args[@]}" .
docker compose --env-file "$runtime_env_file" -f "$compose_file" up -d --no-deps --force-recreate web

web_container_id="$(docker compose --env-file "$runtime_env_file" -f "$compose_file" ps -q web)"
[[ -n "$web_container_id" ]] || { echo "Web container was not created" >&2; exit 1; }
[[ "$(docker inspect --format '{{.State.Status}}' "$web_container_id")" == "running" ]] || {
  echo "Web container is not running" >&2
  exit 1
}
docker exec "$web_container_id" test -s /usr/share/nginx/html/talos-mark.svg

printf 'Web deployment completed. Roll back with image tag: %s\n' "$rollback_tag"

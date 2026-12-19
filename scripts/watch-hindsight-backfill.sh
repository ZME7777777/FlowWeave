#!/usr/bin/env bash

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/watch-hindsight-backfill.sh [options]

Print the aggregate Hindsight history-backfill ledger from the managed Windows
WSL deployment. The script reads neither conversation content nor secrets.

Options:
  --config <path>      Local Windows WSL control config.
                       Default: .local/windows-wsl-control.env
  --interval <seconds> Refresh interval, at least 1 second. Default: 10
  --once               Print one snapshot and exit.
  -h, --help           Show this help.

Press Ctrl-C to stop continuous monitoring.
EOF
}

config_file=".local/windows-wsl-control.env"
interval_seconds=10
once=false

while (($#)); do
  case "$1" in
    --config)
      (($# >= 2)) || { echo "--config requires a path" >&2; exit 2; }
      config_file="$2"
      shift 2
      ;;
    --interval)
      (($# >= 2)) || { echo "--interval requires seconds" >&2; exit 2; }
      interval_seconds="$2"
      shift 2
      ;;
    --once)
      once=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

[[ -f "$config_file" && ! -L "$config_file" ]] || {
  echo "A regular local control config is required: $config_file" >&2
  exit 1
}
[[ "$interval_seconds" =~ ^[0-9]+$ && "$interval_seconds" -ge 1 ]] || {
  echo "--interval must be a positive integer" >&2
  exit 2
}

read_config_value() {
  local key="$1"
  local legacy_key="${1/TALOS_/FLOWWEAVE_}"
  awk -F= -v key="$key" -v legacy="$legacy_key" '
    $1 == key { value = substr($0, length(key) + 2); sub(/\r$/, "", value); found = 1 }
    $1 == legacy { fallback = substr($0, length(legacy) + 2); sub(/\r$/, "", fallback) }
    END { if (found) print value; else print fallback }
  ' "$config_file"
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

read_snapshot() {
  ssh -o BatchMode=yes -o ConnectTimeout=10 "$ssh_target" \
    wsl.exe -u root -e bash -s -- "$wsl_repo_path" "$wsl_deploy_config" <<'REMOTE_SCRIPT'
set -euo pipefail

repo_root="$1"
deploy_config="$2"
cd "$repo_root"

config_dir="$(awk -F= '
  $1 == "TALOS_WSL_CONFIG_DIR" { value = substr($0, length($1) + 2); sub(/\r$/, "", value); found = 1 }
  $1 == "FLOWWEAVE_WSL_CONFIG_DIR" { fallback = substr($0, length($1) + 2); sub(/\r$/, "", fallback) }
  END { if (found) print value; else print fallback }
' "$deploy_config")"
compose_file="$config_dir/docker-compose.yaml"
env_file="$config_dir/.env"

docker compose --env-file "$env_file" -f "$compose_file" ps \
  --format 'SERVICE={{.Service}} STATE={{.State}} STATUS={{.Status}}' worker hindsight

docker compose --env-file "$env_file" -f "$compose_file" exec -T postgres sh -lc '
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "
SELECT chr(84)||chr(79)||chr(84)||chr(65)||chr(76)||chr(61) || count(*)
FROM agent_conversation_bindings
WHERE lifecycle IN (
  chr(65)||chr(67)||chr(84)||chr(73)||chr(86)||chr(69),
  chr(80)||chr(82)||chr(79)||chr(86)||chr(73)||chr(83)||chr(73)||chr(79)||chr(78)||chr(73)||chr(78)||chr(71)
) AND host_kind = chr(65)||chr(71)||chr(69)||chr(78)||chr(84)||chr(95)||chr(87)||chr(79)||chr(82)||chr(75)||chr(83)||chr(80)||chr(65)||chr(67)||chr(69);

SELECT chr(76)||chr(69)||chr(68)||chr(71)||chr(69)||chr(82)||chr(61)
  || COALESCE(s.state, chr(78)||chr(79)||chr(78)||chr(69))
  || chr(58) || COALESCE(s.last_error_code, chr(45))
  || chr(58) || count(*)
FROM agent_conversation_bindings b
LEFT JOIN personal_memory_sync_states s
  ON s.binding_id=b.id AND s.owner_user_id=b.owner_user_id
WHERE b.lifecycle IN (
  chr(65)||chr(67)||chr(84)||chr(73)||chr(86)||chr(69),
  chr(80)||chr(82)||chr(79)||chr(86)||chr(73)||chr(83)||chr(73)||chr(79)||chr(78)||chr(73)||chr(78)||chr(71)
) AND b.host_kind = chr(65)||chr(71)||chr(69)||chr(78)||chr(84)||chr(95)||chr(87)||chr(79)||chr(82)||chr(75)||chr(83)||chr(80)||chr(65)||chr(67)||chr(69)
GROUP BY s.state, s.last_error_code
ORDER BY s.state, s.last_error_code;
"
'
REMOTE_SCRIPT
}

render_snapshot() {
  local snapshot="$1"
  local total=0
  local synced=0
  local synced_with_recheck_error=0
  local line

  while IFS= read -r line; do
    case "$line" in
      TOTAL=*) total="${line#TOTAL=}" ;;
      LEDGER=SYNCED:*)
        local count="${line##*:}"
        if [[ "$count" =~ ^[0-9]+$ ]]; then
          synced=$((synced + count))
          [[ "$line" == "LEDGER=SYNCED:-:"* ]] || \
            synced_with_recheck_error=$((synced_with_recheck_error + count))
        fi
        ;;
    esac
  done <<<"$snapshot"

  printf '\033[H\033[2J'
  printf 'Hindsight 全量历史记忆回填\n'
  printf '北京时间：%s\n\n' "$(TZ=Asia/Shanghai date '+%Y-%m-%d %H:%M:%S')"
  printf '%s\n' "$snapshot" | awk '
    /^SERVICE=/ { print; next }
    /^LEDGER=/ { sub(/^LEDGER=/, ""); print "  " $0; next }
  '
  if [[ "$total" =~ ^[0-9]+$ && "$synced" =~ ^[0-9]+$ && "$total" -gt 0 ]]; then
    awk -v synced="$synced" -v total="$total" \
      'BEGIN { printf "\n进度：%d / %d（%.1f%%）\n", synced, total, synced * 100 / total }'
    if ((synced_with_recheck_error > 0)); then
      printf '其中 %d 条已完成写入；其后例行复读暂不可用，待后续自动复查。\n' \
        "$synced_with_recheck_error"
    fi
  fi
  printf '\n每 %s 秒刷新一次。按 Ctrl-C 停止。\n' "$interval_seconds"
}

while true; do
  snapshot="$(read_snapshot)" || {
    printf '\033[H\033[2J'
    printf 'Hindsight 全量历史记忆回填\n'
    printf '北京时间：%s\n\n' "$(TZ=Asia/Shanghai date '+%Y-%m-%d %H:%M:%S')"
    printf '无法读取远程账本。请检查 Windows WSL 连接与受保护 Compose 服务。\n' >&2
    exit 1
  }
  render_snapshot "$snapshot"
  "$once" && exit 0
  sleep "$interval_seconds"
done

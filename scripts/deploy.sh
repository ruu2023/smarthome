#!/usr/bin/env bash
# 自宅サーバーに入り、origin の最新を取り込んで Podman のサービスを更新する。
set -Eeuo pipefail

DEPLOY_HOST="${DEPLOY_HOST:-ruu@192.168.0.50}"
DEPLOY_BRANCH="${DEPLOY_BRANCH:-master}"

printf 'Deploying origin/%s to %s\n' "$DEPLOY_BRANCH" "$DEPLOY_HOST"

ssh -o BatchMode=yes "$DEPLOY_HOST" bash -s -- "$DEPLOY_BRANCH" <<'REMOTE'
set -Eeuo pipefail

refuse() {
  echo "Refusing to deploy: $1" >&2
  exit 1
}

failed() {
  echo "Deployment failed: $1" >&2
  systemctl --user --no-pager --lines=0 status \
    smarthome-api.service smarthome-homebridge.service smarthome-web.service >&2 || true
  # Homebridge のログにはペアリング番号が出るので、ここでは表示しない。
  journalctl --user --no-pager -n 50 -u smarthome-api.service -u smarthome-web.service >&2 || true
  exit 1
}

wait_for() {
  for _ in $(seq 1 30); do
    if curl -fsS -o /dev/null --max-time 3 "$@" 2>/dev/null; then
      return 0
    fi
    sleep 2
  done
  return 1
}

main() {
  local deploy_branch="$1"
  # Quadlet がこの場所の web/ を読むので、変えるときは deploy/podman/ も直す。
  local deploy_dir="$HOME/Projects/smarthome"
  local config_dir="$HOME/.config/smarthome"
  local quadlet_dir="$HOME/.config/containers/systemd"
  local caddy_image="docker.io/library/caddy:2-alpine"
  local key

  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
  cd "$deploy_dir"

  # 始める前の確認。ここで止まれば、サーバーには何も起きていない。
  [ -z "$(git status --porcelain)" ] ||
    refuse "$deploy_dir has uncommitted changes or untracked files."

  [ -f "$config_dir/env" ] || refuse "$config_dir/env is missing."
  # 足りない名前だけを表示する。値は表示しない。
  for key in LIGHT_IP MEROSS_KEY RM4_IP SMARTHOME_TOKEN; do
    grep -Eq "^$key=.*[^[:space:]]" "$config_dir/env" || refuse "$key is not set in $config_dir/env."
  done

  [ -f "$config_dir/web.env" ] || refuse "$config_dir/web.env is missing."
  grep -Eq '^SITE_HOST=[a-z0-9]([a-z0-9.-]*[a-z0-9])?$' "$config_dir/web.env" ||
    refuse "SITE_HOST in $config_dir/web.env must be a lowercase host name without quotes, http:// or a port."

  podman secret exists smarthome-token ||
    refuse "the podman secret smarthome-token is missing."

  git fetch --prune origin "$deploy_branch"
  git switch "$deploy_branch"
  git merge --ff-only "origin/$deploy_branch"

  # 全部そろうまで :latest と動いているサービスには触らない。
  podman build -t localhost/smarthome-api:next .
  podman build -t localhost/smarthome-homebridge:next ./homebridge
  podman image exists "$caddy_image" || podman pull "$caddy_image"
  podman run --rm --network none --env-file "$config_dir/web.env" \
    -v "$deploy_dir/web/Caddyfile:/etc/caddy/Caddyfile:ro" \
    "$caddy_image" caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
  podman tag localhost/smarthome-api:next localhost/smarthome-api:latest
  podman tag localhost/smarthome-homebridge:next localhost/smarthome-homebridge:latest

  mkdir -p "$quadlet_dir"
  install -m 644 deploy/podman/*.container "$quadlet_dir/"
  systemctl --user daemon-reload

  systemctl --user restart smarthome-api.service || failed "smarthome-api did not start."
  wait_for http://127.0.0.1:4567/health || failed "/health did not respond."

  systemctl --user restart smarthome-homebridge.service smarthome-web.service ||
    failed "smarthome-homebridge or smarthome-web did not start."
  # 予約の一覧を読むだけ。画面から API まで、合言葉も含めてつながることを確かめる。
  wait_for -H 'Host: localhost:8080' http://127.0.0.1:8080/api/schedules ||
    failed "the web page cannot reach the API."
  systemctl --user is-active --quiet smarthome-homebridge.service ||
    failed "smarthome-homebridge is not running."

  printf 'Deployment succeeded: %s\n' "$(git rev-parse --short HEAD)"
  podman ps --filter name=smarthome-
}

# 全体を読み終えてから動かす。途中のコマンドに、残りのスクリプトを標準入力として読ませない。
main "$@" </dev/null
REMOTE

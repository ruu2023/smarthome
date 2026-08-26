#!/usr/bin/env bash
set -Eeuo pipefail

DEPLOY_HOST="${DEPLOY_HOST:-win-note@100.109.170.11}"
DEPLOY_DIR="${DEPLOY_DIR:-/home/win-note/smarthome}"
DEPLOY_BRANCH="${DEPLOY_BRANCH:-master}"

printf 'Deploying origin/%s to %s:%s\n' "$DEPLOY_BRANCH" "$DEPLOY_HOST" "$DEPLOY_DIR"

ssh -o BatchMode=yes "$DEPLOY_HOST" bash -s -- "$DEPLOY_DIR" "$DEPLOY_BRANCH" <<'REMOTE'
set -Eeuo pipefail

deploy_dir="$1"
deploy_branch="$2"
cd "$deploy_dir"

if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "Refusing to deploy: the server worktree has uncommitted changes." >&2
  exit 1
fi

if [ -n "$(git ls-files --others --exclude-standard)" ]; then
  echo "Refusing to deploy: the server worktree has untracked files." >&2
  exit 1
fi

if [ ! -f .env ]; then
  echo "Refusing to deploy: $deploy_dir/.env is missing." >&2
  exit 1
fi

if ! docker network inspect tunnel-net >/dev/null 2>&1; then
  echo "Refusing to deploy: Docker network 'tunnel-net' does not exist." >&2
  exit 1
fi

git fetch --prune origin "$deploy_branch"
git switch "$deploy_branch"
git merge --ff-only "origin/$deploy_branch"

docker compose up -d --build --remove-orphans

for attempt in $(seq 1 30); do
  if docker exec smart-home-app python -c \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4567/health', timeout=2).read()" \
    >/dev/null 2>&1; then
    printf 'Deployment succeeded: %s\n' "$(git rev-parse --short HEAD)"
    docker compose ps
    exit 0
  fi
  sleep 2
done

echo "Deployment failed: health check did not pass within 60 seconds." >&2
docker compose ps >&2
docker compose logs --tail=100 smart-home-app >&2
exit 1
REMOTE

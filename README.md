# smarthome

Flask API for controlling the home air conditioner and Meross light. The app runs on
`win-note` with Docker Compose.

## Deploy

The server keeps its own untracked `.env` containing `MEROSS_EMAIL` and
`MEROSS_PASSWORD`. The deploy script never copies or replaces that file.

1. Commit and push the change to `origin/master`.
2. From this repository, run:

   ```bash
   ./scripts/deploy.sh
   ```

The script connects to `win-note@100.109.170.11`, updates
`/home/win-note/smarthome` using a fast-forward-only merge, rebuilds the Compose
service, and waits for `/health` to respond. It refuses to deploy over server-side
changes or when `.env` or the external Docker network `tunnel-net` is missing.

The target can be overridden when needed:

```bash
DEPLOY_HOST=user@host DEPLOY_DIR=/path/to/smarthome DEPLOY_BRANCH=master ./scripts/deploy.sh
```

Useful server-side commands:

```bash
cd /home/win-note/smarthome
docker compose ps
docker compose logs --tail=100 -f smart-home-app
```

## Scheduling API

Schedules use the `Asia/Tokyo` timezone by default and survive container restarts.
Allowed actions are `light_on`, `light_off`, `light_brightness`,
`light_temperature`, `aircon_on` (cooling 26°C), `aircon_heat24` (heating 24°C),
and `aircon_off`.

Create a daily schedule using standard five-field cron syntax:

```bash
curl -X POST http://localhost:4567/schedules \
  -H 'Content-Type: application/json' \
  -d '{"id":"morning-light","action":"light_brightness","value":40,"cron":"0 7 * * *"}'
```

Create a one-time schedule. A timestamp without an offset is interpreted as Japan time:

```bash
curl -X POST http://localhost:4567/schedules \
  -H 'Content-Type: application/json' \
  -d '{"action":"aircon_on","run_at":"2026-08-27T18:30:00+09:00"}'
```

List or delete schedules:

```bash
curl http://localhost:4567/schedules
curl -X DELETE http://localhost:4567/schedules/morning-light
```

# smarthome

Flask API for controlling the home air conditioner and Meross light. The app runs on
the home server `omarchy` (192.168.0.50) with Docker Compose. It is exposed to the
internet only through the bundled `cloudflared` service (Cloudflare Tunnel); the
app port is bound to `127.0.0.1:4567` on the host.

## Deploy

The server keeps its own untracked secrets: `.env` (containing `MEROSS_EMAIL`,
`MEROSS_PASSWORD` and `SMARTHOME_TOKEN`) and `cloudflared/credentials.json` (tunnel credentials). The
deploy script never copies or replaces those files.

1. Commit and push the change to `origin/master`.
2. From this repository, run:

   ```bash
   ./scripts/deploy.sh
   ```

The script connects to `ruu@192.168.0.50` over SSH, updates
`/home/ruu/Projects/smarthome` using a fast-forward-only merge, rebuilds the Compose
services, and waits for `/health` to respond. It refuses to deploy over server-side
changes or when `.env` or `cloudflared/credentials.json` is missing.

The target can be overridden when needed:

```bash
DEPLOY_HOST=user@host DEPLOY_DIR=/path/to/smarthome DEPLOY_BRANCH=master ./scripts/deploy.sh
```

Useful server-side commands:

```bash
cd /home/ruu/Projects/smarthome
docker compose ps
docker compose logs --tail=100 -f smart-home-app
```

## Authentication

Every endpoint except `/health` requires the `X-Secret-Token` header to match
`SMARTHOME_TOKEN` from `.env`. Requests without it get `401`; if the server has no
token configured, protected endpoints answer `503`. The same token is set as the
`SMARTHOME_TOKEN` environment variable of the Alexa Lambda.

## Alexa Lambda (`lambda/alexa-controller`)

The Alexa skill backend runs on AWS Lambda (`alexa-controller`, `ap-northeast-1`,
Python 3.14). It turns the spoken command into calls to this API via
`https://srv118.ruu-dev.com`.

Secrets live only in the Lambda function's environment variables (`JEV_API_KEY`,
`SMARTHOME_TOKEN`), never in this repository. To deploy the code (AWS CLI credentials
required):

```bash
./scripts/deploy-lambda.sh
```

## Web page (`cloudflare/web-proxy`)

The web page `smarthome.ruu-dev.com` (behind Cloudflare Access) is served entirely by
the Cloudflare Worker `smarthome`, bound to the route `smarthome.ruu-dev.com/*`:

- `public/index.html` is the htmx page, served as Workers static assets. It used to be
  hosted on ConoHa WING.
- `/api/*` is forwarded to `https://srv118.ruu-dev.com` with the `/api` prefix removed,
  adding `X-Secret-Token` from the Worker secret `SMARTHOME_TOKEN` (never stored in
  this repository).
- Any other hostname gets `404`, so the token is never added on the `workers.dev` or
  preview URLs, which are outside Cloudflare Access. `wrangler.toml` also turns those
  URLs off.

Deploy with wrangler (run `npx wrangler login` once first):

```bash
cd cloudflare/web-proxy
npx wrangler deploy
npx wrangler secret put SMARTHOME_TOKEN   # only when the token changes
```

`wrangler.toml` declares no routes, so the dashboard-managed route is kept.

## Scheduling API

Schedules use the `Asia/Tokyo` timezone by default and survive container restarts.
Allowed actions are `light_on`, `light_off`, `light_brightness`,
`light_temperature`, `aircon_on` (cooling 26°C), `aircon_heat24` (heating 24°C),
and `aircon_off`.

Create a daily schedule using standard five-field cron syntax:

```bash
curl -X POST http://localhost:4567/schedules \
  -H "X-Secret-Token: $SMARTHOME_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"id":"morning-light","action":"light_brightness","value":40,"cron":"0 7 * * *"}'
```

Create a one-time schedule. A timestamp without an offset is interpreted as Japan time:

```bash
curl -X POST http://localhost:4567/schedules \
  -H "X-Secret-Token: $SMARTHOME_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"action":"aircon_on","run_at":"2026-08-27T18:30:00+09:00"}'
```

List or delete schedules:

```bash
curl -H "X-Secret-Token: $SMARTHOME_TOKEN" http://localhost:4567/schedules
curl -X DELETE -H "X-Secret-Token: $SMARTHOME_TOKEN" http://localhost:4567/schedules/morning-light
```

## Siri / HomeKit (Homebridge)

The `homebridge` service exposes the light (on/off, brightness) and the air conditioner
(cool 26 °C, heat 24 °C, off) to HomeKit. It runs on the host network, calls the API at
`127.0.0.1:4567`, and reads `SMARTHOME_TOKEN` from `.env` through Compose.

- The plugin is `homebridge/plugins/homebridge-smarthome-api`. Requests are sent one at a
  time, and "off" is sent to the air conditioner twice.
- The first start generates the bridge ID and setup code in the `homebridge-data` volume.
  Keep that volume: deleting it means pairing again. The code is printed by
  `docker logs smart-home-homebridge`.
- The iPhone must be on the server's network (`192.168.0.0/24`), and the firewall must
  allow TCP 51826 from it. Set `HOMEBRIDGE_BIND` in `.env` if the interface is not `wlp2s0`.
- State is what HomeKit last sent; changes made elsewhere are not reflected.
- Tests: `cd homebridge && npm test`

Start or update only this service, without touching the API container:

```bash
docker compose up -d --build --no-deps homebridge
```

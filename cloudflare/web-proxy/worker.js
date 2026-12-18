// Cloudflare Worker on smarthome.ruu-dev.com (behind Cloudflare Access).
// Forwards /api/* to srv118.ruu-dev.com with the /api prefix removed and adds
// X-Secret-Token from the Worker secret SMARTHOME_TOKEN. Other paths are served
// from the static assets in ./public (the htmx page).
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    // Only serve the Access-protected hostname. Any other hostname (workers.dev,
    // preview URLs) bypasses Cloudflare Access and must never get the token.
    if (url.hostname !== 'smarthome.ruu-dev.com') {
      return new Response('Not found', { status: 404 });
    }
    if (url.pathname.startsWith('/api/')) {
      if (!env.SMARTHOME_TOKEN) {
        return new Response('SMARTHOME_TOKEN not configured', { status: 500 });
      }
      url.hostname = 'srv118.ruu-dev.com';
      url.pathname = url.pathname.replace(/^\/api/, '');
      const upstream = new Request(url.toString(), request);
      upstream.headers.set('X-Secret-Token', env.SMARTHOME_TOKEN);
      return fetch(upstream);
    }
    return env.ASSETS.fetch(request);
  }
};

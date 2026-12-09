const origin = 'https://esp32-pet-origin.cooloong.asia';
const routes = new Map([
  ['/', ['GET', 'HEAD']],
  ['/healthz', ['GET', 'HEAD']],
  ['/api/health', ['GET', 'HEAD']],
  ['/api/device/message', ['GET', 'HEAD']],
  ['/api/loong/status', ['GET', 'HEAD']],
  ['/api/loong/message', ['POST']],
]);

function failure(status, error) {
  return Response.json({ error }, {
    status,
    headers: { 'Cache-Control': 'no-store' },
  });
}

export default {
  async fetch(request) {
    const clientUrl = new URL(request.url);
    const methods = routes.get(clientUrl.pathname);
    if (!methods) return failure(404, 'not_found');
    if (!methods.includes(request.method)) return failure(405, 'method_not_allowed');

    const headers = new Headers({ 'Accept-Encoding': 'identity' });
    for (const name of ['Authorization', 'Content-Type']) {
      const value = request.headers.get(name);
      if (value !== null) headers.set(name, value);
    }

    let body;
    if (request.method === 'POST') {
      const length = request.headers.get('Content-Length') ?? '';
      if (!/^[1-9]\d{0,3}$/.test(length) || Number(length) > 2048) {
        return failure(413, 'body_too_large_or_missing_length');
      }
      body = await request.arrayBuffer();
      if (body.byteLength !== Number(length)) return failure(400, 'invalid_body_length');
    }

    const upstreamUrl = new URL(origin);
    upstreamUrl.pathname = clientUrl.pathname;
    upstreamUrl.search = clientUrl.search;
    try {
      const upstream = await fetch(upstreamUrl, {
        method: request.method,
        headers,
        body,
        cache: 'no-store',
        redirect: 'error',
        signal: AbortSignal.timeout(3000),
      });
      const responseHeaders = new Headers({
        'Cache-Control': 'no-store, no-transform',
        'Content-Type': upstream.headers.get('Content-Type') ?? 'application/octet-stream',
        'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer',
      });
      // The ESP32 requires a fixed Content-Length for health and message responses.
      const result = request.method === 'HEAD' ? null : await upstream.arrayBuffer();
      return new Response(result, { status: upstream.status, headers: responseHeaders });
    } catch (error) {
      if (clientUrl.pathname === '/api/health' && !clientUrl.search && !headers.has('Authorization')) {
        console.warn('ESP32 Pet health upstream failed', error.name, error.message);
      }
      return failure(502, 'upstream_unavailable');
    }
  },
};

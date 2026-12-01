#!/usr/bin/env node
/** Local / deployable Node entry. Secrets come from environment only. */
import http from 'node:http';
import {createApp} from './create-app.mjs';

const port = Number(process.env.PORT || 8788);
const host = process.env.HOST || '127.0.0.1';

const {handle} = await createApp(process.env);

const server = http.createServer(async (req, res) => {
  try {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const body = Buffer.concat(chunks);
    const request = new Request('http://' + host + ':' + port + req.url, {
      method: req.method,
      headers: req.headers,
      body: ['GET', 'HEAD'].includes(req.method) ? undefined : body,
    });
    const response = await handle(request);
    res.writeHead(response.status, Object.fromEntries(response.headers));
    const buf = Buffer.from(await response.arrayBuffer());
    res.end(buf);
  } catch (error) {
    console.error('password-auth request failed:', error.name);
    res.writeHead(500, {'Content-Type': 'application/json', 'Cache-Control': 'no-store'});
    res.end(JSON.stringify({error: 'Серверна помилка.'}));
  }
});

server.listen(port, host, () => {
  console.error(`password-auth listening on http://${host}:${port}`);
});

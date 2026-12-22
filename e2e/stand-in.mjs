// A stand-in for the agent's service, on port 8003, so the end-to-end tests
// never reach the one npm run dev starts on port 8002. It records the claims it
// is told to pick back up, and serves them at /calls.
import { createServer } from "node:http";

const calls = [];

createServer((request, response) => {
  if (request.url === "/health") {
    response.end("ok");
    return;
  }
  if (request.url === "/calls") {
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify(calls));
    return;
  }
  const signedOff = request.url.match(/^\/api\/claims\/([^/]+)\/signed-off$/);
  if (signedOff && request.method === "POST") {
    calls.push(signedOff[1]);
    response.end("{}");
    return;
  }
  response.statusCode = 404;
  response.end();
}).listen(8003, "127.0.0.1");

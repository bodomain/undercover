// A stand-in for the agent's service, on port 8003, so the end-to-end tests
// never reach the one npm run dev starts on port 8002. It records the claims it
// is told to pick back up, and serves them at /calls.
import { createServer } from "node:http";

const calls = [];
const starts = [];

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
  if (request.url === "/starts") {
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify(starts));
    return;
  }
  if (
    request.method === "POST" &&
    (request.url === "/api/dispatches" || request.url === "/api/evaluations")
  ) {
    let body = "";
    request.on("data", (chunk) => {
      body += chunk;
    });
    request.on("end", () => {
      starts.push({ path: request.url, ...JSON.parse(body) });
      response.statusCode = 202;
      response.end("{}");
    });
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

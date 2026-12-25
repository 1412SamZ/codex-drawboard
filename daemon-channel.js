// Adapt the daemon's local WebSocket to the board's JSON-lines transport.
// No TCP listener; the only endpoint is Codex's per-user Unix socket.
"use strict";
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const WebSocket = require("ws");

const dir = process.env.CODEX_HOME || path.join(os.homedir(), ".codex");
const sock = path.join(dir, "app-server-control", "app-server-control.sock");
const stat = fs.statSync(sock);
if (!stat.isSocket() || stat.uid !== process.getuid()) process.exit(1);
const ws = new WebSocket("ws+unix://" + fs.realpathSync(sock) + ":/", {
  handshakeTimeout: 2500, perMessageDeflate: false,
});
ws.on("error", () => process.exit(1));
ws.on("close", () => process.exit(0));
ws.on("message", (message) => {
  // Discard unrelated daemon notifications rather than forwarding their content.
  const data = JSON.parse(message.toString());
  if (data.id !== undefined && ("result" in data || "error" in data))
    process.stdout.write(JSON.stringify(data) + "\n");
});
ws.on("open", () => {
  const input = readline.createInterface({ input: process.stdin });
  input.on("line", (line) => ws.send(line));
  input.on("close", () => ws.close());
});

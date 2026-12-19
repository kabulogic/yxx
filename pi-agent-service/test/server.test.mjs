import test from "node:test";
import assert from "node:assert/strict";

import { createPiServer } from "../src/server.mjs";

test("Pi service returns a stub response for an AgentRequest", async () => {
  const server = createPiServer({ mode: "stub" });
  await new Promise((resolve) => server.listen(0, resolve));
  const address = server.address();
  const response = await fetch(`http://127.0.0.1:${address.port}/agent/run`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ run_id: "run-1", operator_id: "ou-1", message: "你好" }),
  });
  const payload = await response.json();
  await new Promise((resolve) => server.close(resolve));

  assert.equal(response.status, 200);
  assert.equal(payload.run_id, "run-1");
  assert.equal(payload.status, "completed");
  assert.equal(payload.text, "你好");
});

test("Pi service rejects AgentRequest without operator_id", async () => {
  const server = createPiServer({ mode: "stub" });
  await new Promise((resolve) => server.listen(0, resolve));
  const address = server.address();
  const response = await fetch(`http://127.0.0.1:${address.port}/agent/run`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ run_id: "run-1", message: "你好" }),
  });
  await new Promise((resolve) => server.close(resolve));

  assert.equal(response.status, 400);
});

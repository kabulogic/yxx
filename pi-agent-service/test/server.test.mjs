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

test("Pi service exposes a session reset endpoint", async () => {
  const { mkdtemp, rm } = await import("node:fs/promises");
  const { tmpdir } = await import("node:os");
  const path = await import("node:path");
  const { createSessionStore } = await import("../src/session_store.mjs");
  const dir = await mkdtemp(path.join(tmpdir(), "pi-session-"));
  const store = createSessionStore({ dir });
  await store.write("tenant:group:chat-1", {
    messages: [], fingerprint: "fp", operator_id: "ou-1",
  });
  const server = createPiServer({ mode: "stub", sessionStore: store });
  await new Promise((resolve) => server.listen(0, resolve));
  const address = server.address();
  const response = await fetch(`http://127.0.0.1:${address.port}/agent/session/reset`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ conversation_id: "tenant:group:chat-1" }),
  });
  const payload = await response.json();
  assert.equal(response.status, 200);
  assert.equal(payload.removed, 1);
  assert.equal(await store.read("tenant:group:chat-1"), null);
  await new Promise((resolve) => server.close(resolve));
  await rm(dir, { recursive: true, force: true });
});

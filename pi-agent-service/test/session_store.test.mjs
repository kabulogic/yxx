import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";

import { createSessionStore } from "../src/session_store.mjs";

test("session store persists messages and trims to the configured limit", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "pi-session-"));
  try {
    const store = createSessionStore({ dir, maxMessages: 4, ttlHours: 1 });
    const messages = Array.from({ length: 6 }, (_, index) => ({
      role: index % 2 ? "assistant" : "user",
      content: [{ type: "text", text: `message-${index}` }],
    }));
    await store.write("tenant:group:chat", {
      messages,
      fingerprint: "fp-1",
      operators: ["ou-1"],
      tenant_key: "tenant",
      updated_at: new Date().toISOString(),
    });
    const record = await store.read("tenant:group:chat");
    assert.equal(record.messages.length, 4);
    assert.equal(record.messages[0].content[0].text, "message-2");
    assert.equal(record.messages[3].content[0].text, "message-5");
    assert.deepEqual(record.operators, ["ou-1"]);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("session store drops expired sessions", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "pi-session-"));
  try {
    const store = createSessionStore({ dir, ttlHours: 1 });
    const old = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString();
    await store.write("tenant:p2p:ou-1", {
      messages: [{ role: "user", content: [{ type: "text", text: "old" }] }],
      fingerprint: "fp",
      updated_at: old,
    });
    assert.equal(await store.read("tenant:p2p:ou-1"), null);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("session store resets by scope and all", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "pi-session-"));
  try {
    const store = createSessionStore({ dir });
    const now = new Date().toISOString();
    await store.write("tenant:group:chat-1", {
      messages: [], fingerprint: "fp", tenant_key: "tenant",
      operators: ["ou-1", "ou-2"], updated_at: now,
    });
    await store.write("tenant:group:chat-2", {
      messages: [], fingerprint: "fp", tenant_key: "tenant",
      operators: ["ou-2"], updated_at: now,
    });
    await store.write("other:group:chat-3", {
      messages: [], fingerprint: "fp", tenant_key: "other",
      operators: ["ou-1"], updated_at: now,
    });
    assert.equal(await store.resetByScope({ tenantKey: "tenant", operatorId: "ou-1" }), 1);
    assert.equal(await store.read("tenant:group:chat-1"), null);
    assert.notEqual(await store.read("tenant:group:chat-2"), null);
    assert.equal(await store.resetAll(), 2);
    assert.equal(await store.read("tenant:group:chat-2"), null);
    assert.equal(await store.read("other:group:chat-3"), null);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

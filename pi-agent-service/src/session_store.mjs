import { createHash, randomBytes } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";

export const DEFAULT_SESSION_DIR = "/data/pi-workspaces/sessions";
export const DEFAULT_TTL_HOURS = 168; // 7 days
export const DEFAULT_MAX_MESSAGES = 20;

function sessionFile(dir, sessionKey) {
  const name = createHash("sha256").update(sessionKey).digest("hex");
  return path.join(dir, `${name}.json`);
}

export function createSessionStore(options = {}) {
  const dir = options.dir || process.env.PI_SESSION_DIR || DEFAULT_SESSION_DIR;
  const ttlMs = Number(
    options.ttlHours || process.env.PI_SESSION_TTL_HOURS || DEFAULT_TTL_HOURS,
  ) * 60 * 60 * 1000;
  const maxMessages = Number(
    options.maxMessages || process.env.PI_SESSION_MAX_MESSAGES || DEFAULT_MAX_MESSAGES,
  );
  const locks = new Map();

  async function withLock(sessionKey, fn) {
    const previous = locks.get(sessionKey) || Promise.resolve();
    let release;
    const gate = new Promise((resolve) => { release = resolve; });
    const queued = previous.then(() => gate);
    locks.set(sessionKey, queued);
    await previous.catch(() => {});
    try {
      return await fn();
    } finally {
      release();
      if (locks.get(sessionKey) === queued) locks.delete(sessionKey);
    }
  }

  async function read(sessionKey) {
    const file = sessionFile(dir, sessionKey);
    try {
      const record = JSON.parse(await fs.readFile(file, "utf8"));
      if (!record || record.session_key !== sessionKey || !Array.isArray(record.messages)) {
        return null;
      }
      const updatedAt = Date.parse(record.updated_at || "");
      if (!Number.isFinite(updatedAt) || Date.now() - updatedAt > ttlMs) {
        await fs.unlink(file).catch(() => {});
        return null;
      }
      return record;
    } catch (error) {
      if (error?.code === "ENOENT" || error instanceof SyntaxError) return null;
      throw error;
    }
  }

  async function write(sessionKey, record) {
    await fs.mkdir(dir, { recursive: true });
    const file = sessionFile(dir, sessionKey);
    const temp = `${file}.${process.pid}.${randomBytes(4).toString("hex")}.tmp`;
    const messages = Array.isArray(record.messages)
      ? record.messages.slice(-maxMessages)
      : [];
    const next = {
      ...record,
      session_key: sessionKey,
      messages,
      updated_at: record.updated_at || new Date().toISOString(),
    };
    await fs.writeFile(temp, JSON.stringify(next), "utf8");
    await fs.rename(temp, file);
  }

  async function reset(sessionKey) {
    return withLock(sessionKey, async () => {
      try {
        await fs.unlink(sessionFile(dir, sessionKey));
        return 1;
      } catch (error) {
        if (error?.code === "ENOENT") return 0;
        throw error;
      }
    });
  }

  async function records() {
    let names;
    try {
      names = await fs.readdir(dir);
    } catch (error) {
      if (error?.code === "ENOENT") return [];
      throw error;
    }
    const result = [];
    for (const name of names) {
      if (!name.endsWith(".json")) continue;
      try {
        const record = JSON.parse(await fs.readFile(path.join(dir, name), "utf8"));
        if (record && typeof record.session_key === "string") result.push(record);
      } catch {
        // Ignore corrupt session files; a later request will start fresh.
      }
    }
    return result;
  }

  async function resetByScope({ tenantKey, operatorId } = {}) {
    let count = 0;
    for (const record of await records()) {
      if (tenantKey && record.tenant_key && record.tenant_key !== tenantKey) continue;
      if (operatorId && !(record.operators || []).includes(operatorId)) continue;
      count += await reset(record.session_key);
    }
    return count;
  }

  async function resetAll() {
    let count = 0;
    for (const record of await records()) {
      count += await reset(record.session_key);
    }
    return count;
  }

  return {
    dir,
    ttlMs,
    maxMessages,
    withLock,
    read,
    write,
    reset,
    resetByScope,
    resetAll,
    sessionFile: (sessionKey) => sessionFile(dir, sessionKey),
  };
}

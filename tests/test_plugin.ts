// Plugin tests for plugin/evolve.ts, run with: bun test tests/test_plugin.ts
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { execFileSync } from "node:child_process";
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const ROOT = resolve(import.meta.dir, "..");
const CLI = join(ROOT, "evolve.py");
const TMP = mkdtempSync(join(tmpdir(), "evolve-plugin-"));
const WORK = join(TMP, "work");
const STORE = join(TMP, "store");
mkdirSync(WORK, { recursive: true });
mkdirSync(STORE, { recursive: true });
// WORK must be a git repo for the high-trust git checks.
execFileSync("git", ["init", "-q"], { cwd: WORK });
execFileSync("git", ["config", "user.email", "test@example.com"], { cwd: WORK });
execFileSync("git", ["config", "user.name", "Evolve Test"], { cwd: WORK });
writeFileSync(join(WORK, "a.txt"), "hello\n");
execFileSync("git", ["add", "a.txt"], { cwd: WORK });
execFileSync("git", ["commit", "-qm", "init"], { cwd: WORK });

const FIXTURE_BIN = join(TMP, "fixture-bin");
mkdirSync(FIXTURE_BIN, { recursive: true });
function fixtureCli(name: string, script: string): string {
  const path = join(FIXTURE_BIN, name);
  writeFileSync(path, `#!/bin/sh\nexec python3 '${script.replace(/'/g, `'\\''`)}' "$@"\n`);
  chmodSync(path, 0o755);
  return path;
}

process.env.EVOLVE_HOME = join(STORE, "evolve");
process.env.MEMO_HOME = join(STORE, "memo");
process.env.REWIND_HOME = join(STORE, "rewind");
// Self-contained fixture CLIs: plugin tests never depend on sibling memo/rewind checkouts.
process.env.MEMO_BIN = fixtureCli("memo", join(ROOT, "tests", "fixtures", "fake_memo.py"));
process.env.REWIND_BIN = fixtureCli("rewind", join(ROOT, "tests", "fixtures", "fake_rewind.py"));
process.env.EVOLVE_BIN = CLI;
process.env.EVOLVE_SNAPSHOT_DEBOUNCE_MS = "15";
process.env.EVOLVE_SNAPSHOT_MIN_INTERVAL_MS = "0";
process.env.EVOLVE_SNAPSHOT_INTERVAL_MS = "0";
process.env.EVOLVE_INGEST_DEBOUNCE_MS = "0";
delete process.env.EVOLVE_DISABLED;

const { default: plugin } = await import("../plugin/evolve.ts");

const DB_PATH = join(process.env.EVOLVE_HOME!, "evolve.db");
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

function cliJson(...args: string[]): any {
  const out = execFileSync(CLI, [...args, "--json"], {
    cwd: WORK,
    env: process.env,
    encoding: "utf8",
  });
  return JSON.parse(out);
}

function cli(...args: string[]): string {
  return execFileSync(CLI, args, { cwd: WORK, env: process.env, encoding: "utf8" });
}

function queryAll<T = any>(sql: string, params: any[] = []): T[] {
  let lastErr: any = null;
  for (let attempt = 0; attempt < 20; attempt++) {
    let db: Database | null = null;
    try {
      db = new Database(DB_PATH);
      // CLI hooks may be writing concurrently; never fail a read on a transient lock.
      db.exec("PRAGMA busy_timeout = 10000;");
      return db.query(sql).all(...params) as T[];
    } catch (error) {
      lastErr = error;
      if (!/locked|busy/i.test(String(error))) throw error;
    } finally {
      try {
        db?.close();
      } catch {
        /* ignore close errors */
      }
    }
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 50);
  }
  throw lastErr;
}

async function waitFor<T>(fn: () => T | null | undefined | false, timeoutMs = 10000, stepMs = 20): Promise<T> {
  const start = Date.now();
  let lastErr: any;
  while (Date.now() - start < timeoutMs) {
    try {
      const v = fn();
      if (v) return v as T;
    } catch (e) {
      lastErr = e;
    }
    await sleep(stepMs);
  }
  throw new Error(`waitFor timeout${lastErr ? `: ${lastErr}` : ""}`);
}

interface Mock {
  ctx: any;
  tools: any[];
  hooks: Record<string, Array<(event: any) => any>>;
  commands: any[];
  prompts: any[];
  sessionContexts: Map<string, any[]>;
  pushEvent: (event: any) => void;
  close: () => void;
  eventTypes: string[];
}

function makeMock(directory: string = WORK): Mock {
  const tools: any[] = [];
  const hooks: Record<string, Array<(event: any) => any>> = {};
  const commands: any[] = [];
  const prompts: any[] = [];
  const sessionContexts = new Map<string, any[]>();
  const eventQueue: any[] = [];
  const waiters: Array<() => void> = [];
  let closed = false;
  const ctx = {
    location: { directory },
    tool: {
      transform: async (cb: any) => {
        cb({ add: (tool: any) => tools.push(tool) });
        return { dispose() {} };
      },
      hook: async (name: string, cb: any) => {
        (hooks[name] ??= []).push(cb);
        return { dispose() {} };
      },
    },
    session: {
      get: async ({ sessionID }: any) => {
        if (sessionID === "ses_bad") throw new Error("session lookup failed");
        return {
          id: sessionID,
          title: `Title ${sessionID}`,
          location: { directory },
          model: { providerID: "test", id: "model" },
        };
      },
      context: async ({ sessionID }: any) => sessionContexts.get(sessionID) ?? [],
      hook: async (name: string, cb: any) => {
        (hooks[name] ??= []).push(cb);
        return { dispose() {} };
      },
      prompt: async (p: any) => {
        prompts.push(p);
      },
    },
    command: {
      transform: async (cb: any) => {
        cb({ add: (c: any) => commands.push(c) });
        return { dispose() {} };
      },
    },
    event: {
      subscribe: ({ signal }: any) => ({
        async *[Symbol.asyncIterator]() {
          while (!signal?.aborted && !closed) {
            if (eventQueue.length) {
              yield eventQueue.shift();
            } else {
              await new Promise<void>((r) => waiters.push(r));
            }
          }
        },
      }),
    },
  };
  const pushEvent = (event: any) => {
    eventQueue.push(event);
    waiters.splice(0).forEach((r) => r());
  };
  const close = () => {
    closed = true;
    waiters.splice(0).forEach((r) => r());
  };
  return { ctx, tools, hooks, commands, prompts, sessionContexts, pushEvent, close, eventTypes: [] };
}

const mock = makeMock();
let evolveTool: any;

beforeAll(async () => {
  await plugin.setup(mock.ctx);
  evolveTool = mock.tools.find((t) => t.name === "evolve");
});

afterAll(() => {
  mock.close();
  rmSync(TMP, { recursive: true, force: true });
});

function userMsg(id: string, text: string, extra: any[] = []) {
  return { role: "user", id, content: [...extra, { type: "text", text }] };
}

async function runContext(event: any) {
  await mock.hooks.context[0](event);
  return event;
}

function seedWorkstreamSnapshot(sessionID: string, key: string, objective: string, firstUser: string, extra: string[] = []) {
  const args = ["workstream", "create", key, "--key", key, "--objective", objective, "--session", sessionID, ...extra];
  cliJson(...args);
  cliJson("snapshot", "--session", sessionID, "--note", firstUser);
}

describe("registration", () => {
  test("registers tool, hooks, command and keeps high-risk actions out of the tool", () => {
    expect(plugin.id).toBe("evolve");
    expect(evolveTool).toBeTruthy();
    const schema = evolveTool.input;
    expect(schema.required).toEqual(["action"]);
    for (const action of [
      "get_identity", "get_context", "get_project_state", "get_session_resume", "get_decisions",
      "start_workstream", "attach_workstream", "update_workstream", "record_decision", "update_session_state",
      "record_feedback", "get_evolution_report", "tag_task", "record_experience",
    ]) {
      expect(schema.properties.action.enum).toContain(action);
    }
    for (const forbidden of ["confirm", "reject", "rollback", "forget", "disable", "experiment", "promote"]) {
      expect(schema.properties.action.enum).not.toContain(forbidden);
    }
    expect(evolveTool.description).toContain("record_decision");
    expect(evolveTool.description).toContain("record_feedback");
    expect(evolveTool.description).toContain("workstream");
    expect(mock.hooks.context?.length).toBe(1);
    expect(mock.hooks.title?.length).toBe(1);
    expect(mock.hooks.compaction?.length).toBe(1);
    expect(mock.hooks["execute.before"]?.length).toBe(1);
    expect(mock.hooks["execute.after"]?.length).toBe(1);
    expect(mock.commands.map((c) => c.name)).toEqual(["evolve"]);
  });
});

describe("context injection", () => {
  test("injects on the first user turn only, caches per message, preserves memo parts, and strips on title", async () => {
    seedWorkstreamSnapshot("ses_prev", "memo-db", "Develop memory storage", "Develop memory storage");

    // First turn of a new session with a clear token match to the workstream key -> auto-attach + resume.
    const first = userMsg("m1", "please continue memo-db");
    const event = { sessionID: "ses_new1", messages: [first] };
    await runContext(event);
    expect(first.content.length).toBe(2);
    const injected: any = first.content[0];
    expect(injected.type).toBe("text");
    expect(injected.metadata).toEqual({ evolve: "context", mode: "first" });
    expect(injected.text.startsWith("<evolve-context>")).toBe(true);
    expect(injected.text.trimEnd().endsWith("</evolve-context>")).toBe(true);
    expect(injected.text).toContain("Workstream: memo-db — Develop memory storage");
    expect(injected.text).toContain("Previous session snapshot");
    expect(injected.text).toContain("Trust: high — git verified");
    expect(injected.text.length).toBeLessThanOrEqual(1500);

    // Second call on the same (already injected) message object is a no-op.
    await runContext(event);
    expect(first.content.length).toBe(2);

    // Fresh copy of the same message (next model step) gets the cached block injected again.
    const fresh = userMsg("m1", "please continue memo-db");
    const eventFresh = { sessionID: "ses_new1", messages: [fresh] };
    await runContext(eventFresh);
    expect(fresh.content.length).toBe(2);
    expect((fresh.content[0] as any).text).toBe(injected.text);

    // Subsequent user turn in the same session: no second evolve block.
    const next = userMsg("m2", "now do the next thing");
    const eventNext = { sessionID: "ses_new1", messages: [fresh, next] };
    await runContext(eventNext);
    expect(next.content.length).toBe(1);

    // Title hook strips both evolve and memo synthetic parts.
    const titleMsg: any = {
      role: "user",
      content: [
        { type: "text", text: "<memo-context>...</memo-context>", metadata: { memo: "context" } },
        { type: "text", text: "<evolve-context>...</evolve-context>", metadata: { evolve: "context", mode: "first" } },
        { type: "text", text: "real title text" },
      ],
    };
    await mock.hooks.title[0]({ messages: [titleMsg] });
    expect(titleMsg.content.length).toBe(1);
    expect(titleMsg.content[0].text).toBe("real title text");
  });

  test("memo synthetic part is ignored as user text and preserved alongside evolve", async () => {
    const memoPart = { type: "text", text: "<memo-context>prefs</memo-context>", metadata: { memo: "context" } };
    const msg = userMsg("m_memo", "continue memo-db", [memoPart]);
    const event = { sessionID: "ses_new2", messages: [msg] };
    await runContext(event);
    expect(msg.content.length).toBe(3);
    const evolveParts = msg.content.filter((p: any) => p?.metadata?.evolve);
    expect(evolveParts.length).toBe(1);
    expect(msg.content.some((p: any) => p?.metadata?.memo)).toBe(true);
    expect((evolveParts[0] as any).text).not.toContain("prefs</memo-context>");
  });

  test("new session without clear match gets candidate list rather than an auto-attached resume", async () => {
    const msg = userMsg("m_cand", "jätkame andmebaasi arendamist");
    const event = { sessionID: "ses_new3", messages: [msg] };
    await runContext(event);
    expect(msg.content.length).toBe(2);
    const text = (msg.content[0] as any).text;
    expect(text).toContain("Workstream candidates");
    expect(text).not.toContain("Previous session snapshot");
    const sess = queryAll("SELECT workstream_id FROM sessions WHERE id='ses_new3'")[0];
    expect(sess.workstream_id).toBeNull();
  });

  test("default CLI resolution uses $HOME/.local/bin and falls back to PATH", async () => {
    const fakeHome = join(TMP, "fake-home");
    const homeBinDir = join(fakeHome, ".local", "bin");
    mkdirSync(homeBinDir, { recursive: true });
    const homeBin = join(homeBinDir, "evolve");
    const q = (p: string) => `'${p.replace(/'/g, `'\\''`)}'`;
    const script = `#!/bin/sh\nexec ${q(CLI)} "$@"\n`;
    writeFileSync(homeBin, script);
    chmodSync(homeBin, 0o755);
    const oldHome = process.env.HOME;
    const oldBin = process.env.EVOLVE_BIN;
    const oldPath = process.env.PATH;
    process.env.HOME = fakeHome;
    delete process.env.EVOLVE_BIN;
    try {
      const viaHome = await evolveTool.execute({ action: "get_identity" }, { sessionID: "ses_home_bin" });
      expect(viaHome.metadata.exitCode).toBe(0);
      expect(viaHome.content).toContain("Evolve");

      const pathBinDir = join(TMP, "path-bin");
      mkdirSync(pathBinDir, { recursive: true });
      const pathBin = join(pathBinDir, "evolve");
      writeFileSync(pathBin, script);
      chmodSync(pathBin, 0o755);
      rmSync(homeBin);
      process.env.PATH = `${pathBinDir}:/usr/bin:/bin`;
      const viaPath = await evolveTool.execute({ action: "get_identity" }, { sessionID: "ses_path_bin" });
      expect(viaPath.metadata.exitCode).toBe(0);
      expect(viaPath.content).toContain("Evolve");
    } finally {
      if (oldHome === undefined) delete process.env.HOME; else process.env.HOME = oldHome;
      if (oldBin === undefined) delete process.env.EVOLVE_BIN; else process.env.EVOLVE_BIN = oldBin;
      if (oldPath === undefined) delete process.env.PATH; else process.env.PATH = oldPath;
    }
  });

  test("disabled or failing CLI fails open without touching the message", async () => {
    process.env.EVOLVE_DISABLED = "1";
    try {
      const m = userMsg("m_dis", "continue memo-db");
      await runContext({ sessionID: "ses_dis", messages: [m] });
      expect(m.content.length).toBe(1);
    } finally {
      delete process.env.EVOLVE_DISABLED;
    }

    const oldBin = process.env.EVOLVE_BIN;
    process.env.EVOLVE_BIN = "/nonexistent/evolve-binary";
    try {
      const m = userMsg("m_fail", "continue memo-db");
      await runContext({ sessionID: "ses_fail_open", messages: [m] });
      expect(m.content.length).toBe(1);
      // context title hook still works
      const msg: any = { content: [{ type: "text", text: "x", metadata: { evolve: "context" } }, { type: "text", text: "y" }] };
      await mock.hooks.title[0]({ messages: [msg] });
      expect(msg.content.length).toBe(1);
    } finally {
      process.env.EVOLVE_BIN = oldBin;
    }
  });
});

describe("compaction", () => {
  test("compaction hook pushes preserve-state prompt and pendingReinject injects on next request without a new user message", async () => {
    seedWorkstreamSnapshot("ses_comp", "comp-ws", "Compaction workstream", "Compaction objective");
    cliJson("session", "update", "--session", "ses_comp", "--objective", "Compaction objective",
      "--next", "Compaction next", "--pending", "Compaction pending");

    // The compaction hook asks the summarizer to preserve the working state.
    const compEvent: any = { sessionID: "ses_comp", system: [] };
    await mock.hooks.compaction[0](compEvent);
    expect(compEvent.system.length).toBe(1);
    const compText = compEvent.system[0].text;
    expect(compText).toContain("[EVOLVE COMPACTION STATE]");
    expect(compText).toContain("Workstream: comp-ws — Compaction workstream");
    expect(compText).toContain("Objective: Compaction objective");
    expect(compText).toContain("Pending: Compaction pending");
    expect(compText).toContain("Next: Compaction next");

    // Wait for the first-turn context of ses_comp? Not needed: simulate post-compaction session state by
    // pushing session.compaction.ended (sets pendingReinject and writes a snapshot).
    mock.pushEvent({ type: "session.compaction.ended", data: { sessionID: "ses_comp" } });
    await waitFor(() => queryAll("SELECT id FROM session_snapshots WHERE session_id='ses_comp' AND trigger='compaction'")[0]);

    // Next model request without a NEW user message: messages still contain 2 user messages (one compacted),
    // none with an evolve part -> pendingReinject must inject mode=compaction anyway.
    const compactedOld = { role: "assistant", content: [{ type: "text", text: "summary of earlier work" }] };
    const oldUser = userMsg("m_c1", "earlier request");
    const latest = userMsg("m_c2", "continue same task");
    const event = { sessionID: "ses_comp", messages: [compactedOld, oldUser, latest] };
    await runContext(event);
    expect(latest.content.length).toBe(2);
    const part: any = latest.content[0];
    expect(part.metadata).toEqual({ evolve: "context", mode: "compaction" });
    expect(part.text).toContain("Compaction objective");
    expect(part.text).toContain("Workstream: comp-ws");

    // pendingReinject is one-shot: a second fresh request (still 2 users, not first turn) does not inject again.
    const followUp = userMsg("m_c2", "continue same task");
    await runContext({ sessionID: "ses_comp", messages: [compactedOld, oldUser, followUp] });
    expect(followUp.content.length).toBe(1);

    // If the old evolve part survived compaction, do not duplicate; pendingReinject is cleared.
    mock.pushEvent({ type: "session.compaction.ended", data: { sessionID: "ses_comp" } });
    await sleep(120);
    const survived = userMsg("m_c3", "continue again", [
      { type: "text", text: "<evolve-context>old</evolve-context>", metadata: { evolve: "context", mode: "first" } },
    ]);
    await runContext({ sessionID: "ses_comp", messages: [oldUser, survived] });
    expect(survived.content.filter((p: any) => p?.metadata?.evolve).length).toBe(1);
    const afterSurvived = userMsg("m_c3", "continue again");
    await runContext({ sessionID: "ses_comp", messages: [oldUser, survived, afterSurvived] });
    expect(afterSurvived.content.length).toBe(1);
  });

  test("compaction hook tolerates an empty project / missing session", async () => {
    const ev: any = { sessionID: "ses_comp_unknown", system: [] };
    await mock.hooks.compaction[0](ev);
    // No data for this unknown project/session -> nothing pushed.
    expect(ev.system.length).toBe(0);
  });
});

describe("tool hooks, snapshots and events", () => {
  test("todowrite feeds snapshot state; rewind undo buffers evidence; execution.succeeded snapshots", async () => {
    mock.sessionContexts.set("ses_tools", [
      { type: "user", text: "Build storage layer" },
      { type: "assistant", content: [{ type: "text", text: "Working on it" }] },
    ]);
    await mock.hooks["execute.before"][0]({
      sessionID: "ses_tools", tool: "todowrite", id: "call_todo",
      input: { todos: [
        { content: "Schema", status: "completed" },
        { content: "Validation", status: "in_progress" },
        { content: "Tests", status: "pending" },
      ] },
    });
    await mock.hooks["execute.after"][0]({ sessionID: "ses_tools", tool: "todowrite", id: "call_todo", status: "completed" });

    // rewind undo (not dry-run) buffers a long-lived evidence event
    await mock.hooks["execute.before"][0]({
      sessionID: "ses_tools", tool: "rewind", id: "call_rw1", input: { action: "undo", paths: ["a.txt"] },
    });
    await mock.hooks["execute.after"][0]({ sessionID: "ses_tools", tool: "rewind", id: "call_rw1", status: "completed" });
    // dry-run must NOT create evidence
    await mock.hooks["execute.before"][0]({
      sessionID: "ses_tools", tool: "rewind", id: "call_rw2", input: { action: "undo", paths: ["a.txt"], dry_run: true },
    });
    await mock.hooks["execute.after"][0]({ sessionID: "ses_tools", tool: "rewind", id: "call_rw2", status: "completed" });
    // failed tool increments error counter
    await mock.hooks["execute.before"][0]({ sessionID: "ses_tools", tool: "shell", id: "call_err", input: { command: "false" } });
    await mock.hooks["execute.after"][0]({ sessionID: "ses_tools", tool: "shell", id: "call_err", status: "error" });

    const evRow = await waitFor(() => queryAll("SELECT * FROM events WHERE session_id='ses_tools' AND type='rewind.undo'")[0]);
    const evPayload = JSON.parse(evRow.payload_json);
    expect(evPayload.action).toBe("undo");
    expect(evPayload.paths).toEqual(["a.txt"]);
    expect(queryAll("SELECT id FROM events WHERE session_id='ses_tools' AND type='rewind.undo'").length).toBe(1);

    mock.pushEvent({ type: "session.execution.succeeded", data: { sessionID: "ses_tools" } });
    const snap = await waitFor(() => queryAll("SELECT * FROM session_snapshots WHERE session_id='ses_tools' ORDER BY id DESC")[0]);
    expect(snap.objective).toBe("Build storage layer");
    expect(JSON.parse(snap.state_json)).toEqual({ completed: ["Schema"], pending: ["Validation", "Tests"], blocked: [] });
    expect(snap.next_action).toBe("Validation");
    const counts = JSON.parse(snap.tool_counts_json);
    expect(counts.todowrite).toBe(1);
    expect(counts.rewind).toBe(2);
    expect(counts.shell).toBe(1);
    expect(snap.tool_errors).toBe(1);
    expect(snap.trigger).toBe("execution");
  });

  test("shutdown flushes immediately; deleted archives session; disposed flushes dirty sessions", async () => {
    // Ensure directory is cached for ses_del via a context call first.
    const m0 = userMsg("m_del0", "hello delete");
    await runContext({ sessionID: "ses_del", messages: [m0] });

    await mock.hooks["execute.before"][0]({ sessionID: "ses_shut", tool: "edit", id: "c1", input: { path: "a.txt" } });
    mock.pushEvent({ type: "session.execution.interrupted", data: { sessionID: "ses_shut", reason: "shutdown" } });
    const shutdownSnap = await waitFor(() => queryAll("SELECT * FROM session_snapshots WHERE session_id='ses_shut' AND trigger='shutdown'")[0]);
    expect(shutdownSnap).toBeTruthy();
    expect(queryAll("SELECT status FROM sessions WHERE id='ses_shut'")[0].status).toBe("idle");

    mock.pushEvent({ type: "session.deleted", data: { sessionID: "ses_del" } });
    const delSnap = await waitFor(() => queryAll("SELECT * FROM session_snapshots WHERE session_id='ses_del' AND trigger='deleted'")[0]);
    expect(delSnap).toBeTruthy();
    const delSession = await waitFor(() => queryAll("SELECT status FROM sessions WHERE id='ses_del'")[0]);
    expect(delSession.status).toBe("archived");

    // disposed flushes any active dirty session
    await mock.hooks["execute.before"][0]({ sessionID: "ses_disposed", tool: "edit", id: "c2", input: { path: "a.txt" } });
    mock.pushEvent({ type: "server.instance.disposed", data: {} });
    const disposedSnap = await waitFor(() => queryAll("SELECT * FROM session_snapshots WHERE session_id='ses_disposed' AND trigger='shutdown'")[0]);
    expect(disposedSnap).toBeTruthy();
  });

  test("telemetry user message excerpts are buffered and deduped in telemetry (not events)", async () => {
    const m = userMsg("m_tel_1", "telemetry excerpt unique-text-123");
    await runContext({ sessionID: "ses_tel", messages: [m] });
    // same message again (tool loop) must not duplicate
    await runContext({ sessionID: "ses_tel", messages: [m] });
    const row = await waitFor(() => queryAll("SELECT * FROM telemetry WHERE source_event_id LIKE 'msg:ses_tel:m_tel_1'")[0]);
    expect(row.type).toBe("user.message.excerpt");
    expect(JSON.parse(row.payload_json).excerpt).toContain("unique-text-123");
    expect(queryAll("SELECT id FROM telemetry WHERE source_event_id LIKE 'msg:ses_tel:m_tel_1'").length).toBe(1);
    expect(queryAll("SELECT id FROM events WHERE session_id='ses_tel'").length).toBe(0);
  });
});

describe("feedback and automatic reflection", () => {
  test("record_feedback and get_evolution_report tool actions round-trip and validate", async () => {
    const ctx = { sessionID: "ses_fb_tool" };
    for (const args of [
      { action: "record_feedback" },
      { action: "record_feedback", category: "planning", signal: "negative" },
      { action: "record_feedback", category: "bogus", signal: "negative", reason: "x" },
      { action: "record_feedback", category: "planning", signal: "bad", reason: "x" },
      { action: "record_feedback", category: "planning", signal: "negative", reason: "x", effect: "supports" },
      { action: "record_feedback", category: "planning", signal: "negative", reason: "x", lesson_id: -1 },
    ]) {
      const res = await evolveTool.execute(args, ctx);
      expect(res.content).toContain("evolve:");
    }
    const res = await evolveTool.execute({
      action: "record_feedback", category: "planning", signal: "negative", reason: "plan-before-edit",
      summary: "Agent started editing before planning", task_id: "tool-fb-task",
    }, ctx);
    expect(res.metadata.exitCode).toBe(0);
    expect(res.content).toContain("saved feedback #");
    const row = queryAll("SELECT * FROM feedback WHERE session_id='ses_fb_tool' ORDER BY id DESC")[0];
    expect(row.source).toBe("agent");
    expect(row.category).toBe("planning");
    expect(row.signal).toBe("negative");
    expect(row.reason).toBe("plan-before-edit");
    expect(row.summary).toBe("Agent started editing before planning");
    expect(row.task_id).toBe("tool-fb-task");
    const report = await evolveTool.execute({ action: "get_evolution_report" }, ctx);
    expect(report.metadata.exitCode).toBe(0);
    expect(report.content).toContain("Cooperation report");
    expect(report.content).toContain("Collaboration Friction Score");
    expect(report.content).toContain("corrections");
  });

  test("idle event triggers rate-limited automatic reflect without touching memo/lessons rules", async () => {
    cliJson("feedback", "add", "--category", "workflow", "--signal", "negative", "--reason", "auto-reflect-test",
      "--summary", "Keep automatic reflection candidates", "--session", "ses_auto_reflect_1", "--task-id", "AR1");
    cliJson("feedback", "add", "--category", "workflow", "--signal", "negative", "--reason", "auto-reflect-test",
      "--summary", "Keep automatic reflection candidates", "--session", "ses_auto_reflect_2", "--task-id", "AR2");
    const oldMin = process.env.EVOLVE_REFLECT_MIN_INTERVAL_MS;
    process.env.EVOLVE_REFLECT_MIN_INTERVAL_MS = "0";
    try {
      mock.pushEvent({ type: "session.idle", data: { sessionID: "ses_auto_reflect_2" } });
      const lesson = await waitFor(() => queryAll(
        "SELECT * FROM lessons WHERE key='workflow.auto-reflect-test' AND status='candidate'",
      )[0]);
      expect(lesson.scope).toBe("project");
      expect(lesson.supporting_evidence).toBe(2);
      // automatic reflection must not write memo preferences (no confirmed rule, no sync ops)
      expect(queryAll("SELECT id FROM sync_operations WHERE payload_json LIKE '%auto-reflect-test%'").length).toBe(0);
    } finally {
      if (oldMin === undefined) delete process.env.EVOLVE_REFLECT_MIN_INTERVAL_MS;
      else process.env.EVOLVE_REFLECT_MIN_INTERVAL_MS = oldMin;
    }
  });

  test("closed learning loop: correction -> reflection -> confirm -> next-session context -> report", async () => {
    const oldMin = process.env.EVOLVE_REFLECT_MIN_INTERVAL_MS;
    const oldBudget = process.env.EVOLVE_CONTEXT_BUDGET;
    process.env.EVOLVE_REFLECT_MIN_INTERVAL_MS = "0";
    process.env.EVOLVE_CONTEXT_BUDGET = "4000";
    try {
      // 1-2) Two distinct tasks/sessions: the agent records the user's correction via the tool.
      const fb1 = await evolveTool.execute({
        action: "record_feedback", category: "planning", signal: "negative",
        reason: "plan-before-edit-loop", summary: "Agent edited files before making a plan",
        task_id: "loop-task-1",
      }, { sessionID: "ses_loop_a" });
      expect(fb1.metadata.exitCode).toBe(0);
      const fb2 = await evolveTool.execute({
        action: "record_feedback", category: "planning", signal: "negative",
        reason: "plan-before-edit-loop", summary: "Agent edited files before making a plan",
        task_id: "loop-task-2",
      }, { sessionID: "ses_loop_b" });
      expect(fb2.metadata.exitCode).toBe(0);

      // 3-4) session.idle triggers automatic reflection -> lesson candidate (still not a rule).
      mock.pushEvent({ type: "session.idle", data: { sessionID: "ses_loop_b" } });
      const candidate = await waitFor(() => queryAll(
        "SELECT * FROM lessons WHERE key='planning.plan-before-edit-loop' AND status='candidate'",
      )[0]);
      expect(candidate.supporting_evidence).toBe(2);
      expect(queryAll(
        "SELECT id FROM sync_operations WHERE payload_json LIKE '%plan-before-edit-loop%'",
      ).length).toBe(0);

      // 5) The user confirms the candidate from the CLI (CLI-only high-risk action) -> memo pref sync.
      const confirmed = cliJson("learn", "confirm", String(candidate.id),
        "--statement", "Plan before editing files");
      expect(confirmed.ok).toBe(true);
      expect(confirmed.lesson.status).toBe("confirmed");
      expect(confirmed.lesson.memo_sync_state).toBe("applied");
      const fakePrefs = JSON.parse(readFileSync(
        join(process.env.MEMO_HOME!, "fake_memo_state.json"), "utf8",
      ));
      expect(fakePrefs.some((p: any) =>
        p.key === "evolve-planning.plan-before-edit-loop"
        && p.body === "Plan before editing files" && !p.archived)).toBe(true);

      // 6) The next session in the project receives the confirmed lesson in <evolve-context>.
      const nextMsg = userMsg("m_loop_next", "continue the next task carefully");
      const nextEvent = { sessionID: "ses_loop_next", messages: [nextMsg] };
      await runContext(nextEvent);
      expect(nextMsg.content.length).toBe(2);
      const injected = (nextMsg.content[0] as any).text;
      expect(injected).toContain("Confirmed lessons: Plan before editing files");
      expect(queryAll(
        "SELECT id FROM telemetry WHERE type='context.injected' AND session_id='ses_loop_next'",
      ).length).toBe(1);

      // 7) The friction report measures the higher pre-confirmation sessions vs the clean new session.
      const report = cliJson("report", "--since", "all");
      expect(report.counts.lessons_confirmed).toBeGreaterThanOrEqual(1);
      const scores = Object.fromEntries(
        report.friction.by_session.map((s: any) => [s.session_id, s.score]),
      );
      expect(scores.ses_loop_a).toBeGreaterThan(0);
      expect(scores.ses_loop_b).toBeGreaterThan(0);
      expect(scores.ses_loop_next).toBe(0);

      // Audit trail of the loop is recorded as long-lived events.
      const eventTypes = queryAll(
        "SELECT type FROM events WHERE type IN ('feedback.recorded','lesson.candidate_created','lesson.confirmed')",
      ).map((r: any) => r.type);
      expect(eventTypes).toContain("feedback.recorded");
      expect(eventTypes).toContain("lesson.candidate_created");
      expect(eventTypes).toContain("lesson.confirmed");
    } finally {
      if (oldMin === undefined) delete process.env.EVOLVE_REFLECT_MIN_INTERVAL_MS;
      else process.env.EVOLVE_REFLECT_MIN_INTERVAL_MS = oldMin;
      if (oldBudget === undefined) delete process.env.EVOLVE_CONTEXT_BUDGET;
      else process.env.EVOLVE_CONTEXT_BUDGET = oldBudget;
    }
  });
});

describe("project disable gate", () => {
  test("disable --project stops context injection and snapshots; enable restores them", async () => {
    seedWorkstreamSnapshot("ses_gate_seed", "phase2-gate", "Phase 2 gate workstream", "Gate objective");
    const before = userMsg("m_gate_before", "continue phase2-gate");
    await runContext({ sessionID: "ses_gate_before", messages: [before] });
    expect(before.content.length).toBe(2);
    expect((before.content[0] as any).text).toContain("Workstream: phase2-gate");

    try {
      cliJson("disable", "--project");
      expect(cliJson("status").project_disabled).toBe(true);

      // Disabled project: context hook must fail open without touching the message or creating a session.
      const blocked = userMsg("m_gate_blocked", "continue phase2-gate");
      await runContext({ sessionID: "ses_gate_blocked", messages: [blocked] });
      expect(blocked.content.length).toBe(1);
      expect(queryAll("SELECT id FROM sessions WHERE id='ses_gate_blocked'").length).toBe(0);

      // Event-driven snapshot for a disabled project is skipped (no snapshot row).
      mock.pushEvent({ type: "session.execution.succeeded", data: { sessionID: "ses_gate_snap" } });
      await sleep(200);
      expect(queryAll("SELECT id FROM session_snapshots WHERE session_id='ses_gate_snap'").length).toBe(0);
    } finally {
      cli("enable", "--project");
    }

    expect(cliJson("status").project_disabled).toBe(false);
    const after = userMsg("m_gate_after", "continue phase2-gate");
    await runContext({ sessionID: "ses_gate_after", messages: [after] });
    expect(after.content.length).toBe(2);
    expect((after.content[0] as any).text).toContain("Workstream: phase2-gate");
  });
});

describe("evolve tool", () => {
  const ctx = { sessionID: "ses_tool" };

  test("validation errors are friendly and do not crash", async () => {
    expect((await evolveTool.execute({ action: "banana" }, ctx)).content).toContain("unknown action");
    expect((await evolveTool.execute({ action: "get_context" }, ctx)).content).toContain('requires a non-empty "query"');
    expect((await evolveTool.execute({ action: "start_workstream" }, ctx)).content).toContain('requires "name"');
    expect((await evolveTool.execute({ action: "attach_workstream" }, ctx)).content).toContain('requires "workstream"');
    expect((await evolveTool.execute({ action: "update_workstream", workstream: "x" }, ctx)).content).toContain("needs at least one");
    expect((await evolveTool.execute({ action: "record_decision" }, ctx)).content).toContain('requires "decision"');
    expect((await evolveTool.execute({ action: "update_session_state" }, ctx)).content).toContain("needs at least one");
    expect((await evolveTool.execute({ action: "tag_task" }, ctx)).content).toContain('requires "task_class"');
    expect((await evolveTool.execute({ action: "tag_task", task_class: "bugfix-isolated", signals: "bad" }, ctx)).content)
      .toContain('requires "signals" to be an object');
    expect((await evolveTool.execute({ action: "record_experience" }, ctx)).content)
      .toContain('requires "statement"');
    expect((await evolveTool.execute({ action: "record_experience", statement: "x", environment: "bad" }, ctx)).content)
      .toContain('requires "environment" to be an object');
  });

  test("workstream, decision, state and read actions round-trip", async () => {
    const r1 = await evolveTool.execute({ action: "get_identity" }, ctx);
    expect(r1.metadata.exitCode).toBe(0);
    expect(r1.content).toContain("Evolve");
    expect(r1.content).toContain("reio-primary");

    const r2 = await evolveTool.execute({
      action: "start_workstream", name: "Tool Feature", key: "tool-feature", objective: "Build tool feature",
    }, ctx);
    expect(r2.metadata.exitCode).toBe(0);
    expect(r2.content).toContain("created workstream tool-feature");
    expect(r2.content).toContain("attached session ses_tool");

    const r3 = await evolveTool.execute({ action: "attach_workstream", workstream: "tool-feature" }, ctx);
    expect(r3.metadata.exitCode).toBe(0);
    expect(r3.content).toContain("attached session ses_tool");

    const r4 = await evolveTool.execute({ action: "get_session_resume" }, ctx);
    expect(r4.metadata.exitCode).toBe(0);
    expect(r4.content).toContain("Workstream: tool-feature — Build tool feature");

    const r5 = await evolveTool.execute({
      action: "record_decision", decision: "Use SQLite for tool state",
      reasoning: ["Simple local setup"], alternatives: ["PostgreSQL"],
    }, ctx);
    expect(r5.metadata.exitCode).toBe(0);
    expect(r5.content).toContain("saved decision #");
    // tool decision used --source agent and session
    const dec = queryAll("SELECT * FROM decisions WHERE decision='Use SQLite for tool state'")[0];
    expect(dec.session_id).toBe("ses_tool");
    expect(dec.source).toBe("agent");
    expect(JSON.parse(dec.reasoning_json)).toEqual(["Simple local setup"]);
    expect(JSON.parse(dec.alternatives_json)).toEqual(["PostgreSQL"]);

    const r6 = await evolveTool.execute({ action: "get_decisions" }, ctx);
    expect(r6.content).toContain("Use SQLite for tool state");
    expect(r6.content).toContain("Simple local setup");

    const r7 = await evolveTool.execute({ action: "get_context", query: "SQLite PostgreSQL" }, ctx);
    expect(r7.metadata.exitCode).toBe(0);
    expect(r7.content).toContain("Use SQLite for tool state");

    const r8 = await evolveTool.execute({
      action: "update_session_state", objective: "Ship tool integration",
      next_action: "Run tests", pending: ["Write tests", "Update docs"],
    }, ctx);
    expect(r8.metadata.exitCode).toBe(0);
    expect(r8.content).toContain("updated session ses_tool");

    const r8b = await evolveTool.execute({
      action: "tag_task", task_class: "bugfix-isolated",
      signals: { isolated_bug: true, stable_architecture: true },
    }, ctx);
    expect(r8b.metadata.exitCode).toBe(0);
    expect(r8b.content).toContain("tagged session ses_tool");
    const tagRow = queryAll("SELECT task_class, task_signals_json FROM sessions WHERE id='ses_tool'")[0];
    expect(tagRow.task_class).toBe("bugfix-isolated");
    const tagSignals = JSON.parse(tagRow.task_signals_json);
    expect(tagSignals.isolated_bug).toBe(true);
    expect(tagSignals.stable_architecture).toBe(true);

    const r8c = await evolveTool.execute({
      action: "record_experience", statement: "Remember isolated bug scope before edits",
      kind: "gotcha", scope: "global", environment: { os: "test", tag: "plugin" },
    }, ctx);
    expect(r8c.metadata.exitCode).toBe(0);
    expect(r8c.content).toContain("saved experience #");
    const expRow = queryAll("SELECT * FROM experiences ORDER BY id DESC")[0];
    expect(expRow.source).toBe("agent");
    expect(expRow.trust).toBe("local_verified");
    expect(expRow.kind).toBe("gotcha");
    expect(expRow.statement).toBe("Remember isolated bug scope before edits");
    expect(JSON.parse(expRow.environment_json)).toEqual({ os: "test", tag: "plugin" });

    const r9 = await evolveTool.execute({ action: "get_project_state" }, ctx);
    expect(r9.metadata.exitCode).toBe(0);
    expect(r9.content).toContain("tool-feature");
    expect(r9.content).toContain("Active decisions: 1");

    const r10 = await evolveTool.execute({
      action: "update_workstream", workstream: "tool-feature", status: "completed", objective: "Shipped tool feature",
    }, ctx);
    expect(r10.metadata.exitCode).toBe(0);
    expect(r10.content).toContain("updated workstream tool-feature");

    // slash command posts a resume/status card without starting a new turn
    const cmd = mock.commands.find((c) => c.name === "evolve");
    await cmd.execute({ sessionID: "ses_tool" });
    const prompt = mock.prompts[mock.prompts.length - 1];
    expect(prompt.sessionID).toBe("ses_tool");
    expect(prompt.delivery).toBe("steer");
    expect(prompt.resume).toBe(false);
    expect(prompt.text).toContain("Evolve:");
  });
});

describe("lifecycle (owner registry, periodic snapshots)", () => {
  test("periodic timer snapshots only dirty sessions, then a new setup takes ownership and old hooks are inert", async () => {
    const mockT = makeMock();
    process.env.EVOLVE_SNAPSHOT_INTERVAL_MS = "40";
    process.env.EVOLVE_SNAPSHOT_DEBOUNCE_MS = "60000";
    process.env.EVOLVE_SNAPSHOT_MIN_INTERVAL_MS = "0";
    await plugin.setup(mockT.ctx);
    const tool = mockT.tools.find((t) => t.name === "evolve");
    expect(tool).toBeTruthy();

    // mark activity via a tool hook; periodic timer should pick it up without any idle/execution event
    await mockT.hooks["execute.before"][0]({ sessionID: "ses_periodic", tool: "edit", id: "p1", input: {} });
    const snap = await waitFor(
      () => queryAll("SELECT * FROM session_snapshots WHERE session_id='ses_periodic' AND trigger='periodic'")[0],
      10000,
      30,
    );
    expect(snap).toBeTruthy();

    // New setup supersedes mockT: old context hook must be inert, new one injects.
    const mockU = makeMock();
    process.env.EVOLVE_SNAPSHOT_INTERVAL_MS = "0";
    await plugin.setup(mockU.ctx);
    const oldMsg = userMsg("m_old", "continue memo-db");
    await mockT.hooks.context[0]({ sessionID: "ses_owner_old", messages: [oldMsg] });
    expect(oldMsg.content.length).toBe(1);

    const newTool = mockU.tools.find((t) => t.name === "evolve");
    expect(newTool).toBeTruthy();
    const ident = await newTool.execute({ action: "get_identity" }, { sessionID: "ses_owner_new" });
    expect(ident.metadata.exitCode).toBe(0);
    expect(ident.content).toContain("Evolve");
    // fresh owner hook still injects candidates/resume for a new session
    const newMsg = userMsg("m_new", "continue memo-db");
    await mockU.hooks.context[0]({ sessionID: "ses_owner_new", messages: [newMsg] });
    expect(newMsg.content.length).toBe(2);

    // A plugin instance loaded for ANOTHER workspace directory must not disable mockU,
    // and its global event subscription must ignore sessions from other workspaces.
    const OTHER = join(TMP, "other-work");
    mkdirSync(OTHER, { recursive: true });
    const mockV = makeMock(OTHER);
    process.env.EVOLVE_SNAPSHOT_INTERVAL_MS = "0";
    await plugin.setup(mockV.ctx);

    const stillU = userMsg("m_u_still", "continue memo-db");
    await mockU.hooks.context[0]({ sessionID: "ses_owner_u_still", messages: [stillU] });
    expect(stillU.content.length).toBe(2);
    expect((stillU.content[0] as any).text).toContain("Workstream: memo-db");

    // mockV receives a server-wide event for a session whose real directory is WORK (not OTHER).
    mockV.ctx.session.get = async ({ sessionID }: any) => ({
      id: sessionID, title: "foreign", location: { directory: WORK },
    });
    mockV.pushEvent({ type: "session.execution.succeeded", data: { sessionID: "ses_scope_foreign" } });
    await sleep(120);
    expect(queryAll("SELECT id FROM session_snapshots WHERE session_id='ses_scope_foreign'").length).toBe(0);

    mockT.close();
    mockU.close();
    mockV.close();
  });
});

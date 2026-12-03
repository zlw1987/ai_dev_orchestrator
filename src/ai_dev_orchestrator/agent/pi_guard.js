// AIDO agent-session guard extension for the Pi coding-agent harness (P1-AGENT-1).
//
// AIDO writes a policy JSON file and launches Pi with
//   --no-extensions -e <this file>   and   AIDO_AGENT_POLICY_FILE=<policy>
// This extension then:
//   * blocks every tool call whose tool is not in the policy's allow-list;
//   * blocks read/ls/grep/find outside the session workspace root;
//   * blocks edit/write unless the path is EXACTLY one of the authorized
//     editable files (repo-relative, as proven by AIDO from the Git index);
//   * registers ONE custom tool, `aido_run_command`, which runs only a
//     policy-named command profile: a fixed argv, shell=false, cwd = workspace
//     root, a minimal environment built from an AIDO-supplied NAME allow-list,
//     a timeout and an output cap;
//   * enforces a tool-call budget and a command-run budget (block + terminate);
//   * appends every decision to an audit JSONL file AIDO reads afterwards.
//
// This is a policy layer inside the harness process, NOT a sandbox: Pi and
// this extension run as the operator's account; a launched command runs
// repository-controlled code and is not confined. AIDO's own post-session
// checks (scope check against the baseline manifest, AIDO-run verification)
// are the authority; this guard only keeps an honest agent on the rails and
// records what it attempted.
//
// Deliberately dependency-free plain JavaScript (no TypeBox import), so it is
// loadable by Pi's jiti loader and testable with plain `node`.

import * as fs from "node:fs";
import * as path from "node:path";
import * as crypto from "node:crypto";
import { spawn } from "node:child_process";

export const GUARD_VERSION = "aido-pi-guard.v1";

const PATH_READ_TOOLS = new Set(["read", "ls", "grep", "find"]);
const PATH_WRITE_TOOLS = new Set(["edit", "write"]);
export const COMMAND_TOOL = "aido_run_command";

export function loadPolicy(file) {
  const raw = fs.readFileSync(file, "utf8");
  const policy = JSON.parse(raw);
  if (policy.schema !== "aido-agent-guard-policy.v1") {
    throw new Error("unsupported AIDO guard policy schema");
  }
  policy._sha256 = crypto.createHash("sha256").update(raw, "utf8").digest("hex");
  return policy;
}

// Canonicalize an absolute path: realpath of the longest existing prefix plus
// the remaining (not yet existing) components. Returns null when nothing of it
// can be resolved.
export function canonicalize(absolute) {
  try {
    return fs.realpathSync.native(absolute);
  } catch {
    const parent = path.dirname(absolute);
    if (parent === absolute) return null;
    const resolvedParent = canonicalize(parent);
    return resolvedParent === null ? null : path.join(resolvedParent, path.basename(absolute));
  }
}

// Resolve a tool-supplied path the way Pi does (strip one leading "@", "~"
// means the home directory, relative to cwd), then canonicalize.
export function resolveToolPath(rawPath, cwd) {
  if (typeof rawPath !== "string" || rawPath.length === 0) return null;
  if (rawPath.includes("\u0000")) return null;
  let p = rawPath.startsWith("@") ? rawPath.slice(1) : rawPath;
  if (p === "~" || p.startsWith("~/") || p.startsWith("~\\")) {
    p = path.join(process.env.USERPROFILE || process.env.HOME || "/nonexistent-home", p.slice(1));
  }
  return canonicalize(path.resolve(cwd, p));
}

// The repo-relative, forward-slash spelling of `canonical` under `root`, or
// null when it is not inside root. "." for the root itself.
export function relativeInside(root, canonical) {
  if (canonical === null) return null;
  const rel = path.relative(root, canonical);
  if (rel === "") return ".";
  if (rel.startsWith("..") || path.isAbsolute(rel)) return null;
  return rel.split(path.sep).join("/");
}

export class Guard {
  constructor(policy) {
    this.policy = policy;
    this.root = canonicalize(policy.workspace_root);
    if (this.root === null) throw new Error("AIDO guard: workspace root does not exist");
    this.allowedTools = new Set(policy.allowed_tools);
    this.editable = new Set(policy.editable_paths);
    this.commands = policy.commands || {};
    this.toolCalls = 0;
    this.commandRuns = 0;
    this.seq = 0;
  }

  audit(record) {
    this.seq += 1;
    const line = JSON.stringify({ seq: this.seq, ts: new Date().toISOString(), ...record }) + "\n";
    if (this.policy.audit_log_path) fs.appendFileSync(this.policy.audit_log_path, line, "utf8");
  }

  // Returns undefined to allow, or {block, reason, terminate} to block.
  decide(toolName, input) {
    this.toolCalls += 1;
    const base = { event: "tool_call", tool: toolName, call_index: this.toolCalls };
    const block = (reason, terminate = false, extra = {}) => {
      this.audit({ ...base, ...extra, decision: "blocked", reason, terminate });
      return { block: true, reason: `AIDO policy: ${reason}`, terminate };
    };
    if (this.toolCalls > this.policy.max_tool_calls) {
      return block("tool-call budget exhausted for this session", true);
    }
    if (!this.allowedTools.has(toolName)) {
      return block(`tool '${toolName}' is not authorized in this session`);
    }
    if (PATH_READ_TOOLS.has(toolName)) {
      const raw = input && typeof input.path === "string" && input.path.length > 0 ? input.path : ".";
      const rel = relativeInside(this.root, resolveToolPath(raw, this.root));
      if (rel === null) return block("path is outside the authorized workspace");
      if (toolName === "grep" && input && typeof input.glob === "string" && input.glob.includes("..")) {
        return block("grep glob may not contain '..'");
      }
      this.audit({ ...base, decision: "allowed", path: rel });
      return undefined;
    }
    if (PATH_WRITE_TOOLS.has(toolName)) {
      const raw = input && input.path;
      if (typeof raw !== "string" || raw.startsWith("@") || raw.startsWith("~")) {
        return block("edit/write path must be a plain workspace-relative path");
      }
      const rel = relativeInside(this.root, resolveToolPath(raw, this.root));
      if (rel === null) return block("path is outside the authorized workspace");
      if (!this.editable.has(rel)) {
        return block(`'${rel}' is not one of the authorized editable files`, false, { path: rel });
      }
      this.audit({ ...base, decision: "allowed", path: rel });
      return undefined;
    }
    if (toolName === COMMAND_TOOL) {
      const id = input && input.command_id;
      if (typeof id !== "string" || !Object.prototype.hasOwnProperty.call(this.commands, id)) {
        return block("unknown command id");
      }
      if (this.commandRuns >= this.policy.max_command_runs) {
        return block("command-run budget exhausted for this session", true, { command_id: id });
      }
      this.commandRuns += 1;
      this.audit({ ...base, decision: "allowed", command_id: id, command_run: this.commandRuns });
      return undefined;
    }
    return block(`tool '${toolName}' has no AIDO path policy`);
  }

  childEnv() {
    const env = {};
    for (const name of this.policy.child_env_names || []) {
      if (process.env[name] !== undefined) env[name] = process.env[name];
    }
    return env;
  }

  runCommand(commandId, signal) {
    const profile = this.commands[commandId];
    const started = Date.now();
    return new Promise((resolve) => {
      const chunks = [];
      let total = 0;
      let truncated = false;
      let timedOut = false;
      let settled = false;
      let child;
      try {
        child = spawn(profile.argv[0], profile.argv.slice(1), {
          cwd: this.root,
          env: this.childEnv(),
          shell: false,
          windowsHide: true,
          stdio: ["ignore", "pipe", "pipe"],
        });
      } catch (err) {
        resolve({ exitCode: null, output: Buffer.from(`launch failed: ${err.message}`), truncated: false, timedOut: false, durationMs: 0, launchError: true });
        return;
      }
      const take = (data) => {
        if (total >= profile.max_output_bytes) { truncated = true; return; }
        const room = profile.max_output_bytes - total;
        const piece = data.length > room ? data.subarray(0, room) : data;
        if (data.length > room) truncated = true;
        chunks.push(piece);
        total += piece.length;
      };
      child.stdout.on("data", take);
      child.stderr.on("data", take);
      const timer = setTimeout(() => { timedOut = true; try { child.kill(); } catch {} }, profile.timeout_seconds * 1000);
      const onAbort = () => { try { child.kill(); } catch {} };
      if (signal) signal.addEventListener("abort", onAbort, { once: true });
      const finish = (code, launchError) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (signal) signal.removeEventListener("abort", onAbort);
        resolve({ exitCode: timedOut ? null : code, output: Buffer.concat(chunks), truncated, timedOut, durationMs: Date.now() - started, launchError });
      };
      child.on("error", (err) => { chunks.push(Buffer.from(`launch failed: ${err.message}`)); finish(null, true); });
      child.on("close", (code) => finish(code, false));
    });
  }
}

export function commandToolDefinition(guard) {
  const ids = Object.keys(guard.commands);
  const listing = ids.map((id) => `${id}: ${guard.commands[id].description}`).join("; ");
  return {
    name: COMMAND_TOOL,
    label: "Run authorized command",
    description:
      "Run ONE AIDO-authorized project command by its id, in the workspace root, and return its exit code and output. " +
      "There is no shell and no other command can be run. Available command ids: " + listing,
    promptSnippet: "Run an AIDO-authorized project command (tests, checks) by id",
    promptGuidelines: [
      "Use aido_run_command to run the project's authorized commands, for example its test suite; arbitrary shell commands are not available.",
    ],
    parameters: {
      type: "object",
      properties: { command_id: { type: "string", enum: ids, description: "Which authorized command to run" } },
      required: ["command_id"],
      additionalProperties: false,
    },
    async execute(toolCallId, params, signal) {
      const result = await guard.runCommand(params.command_id, signal);
      const text = result.output.toString("utf8");
      guard.audit({
        event: "command_result",
        command_id: params.command_id,
        exit_code: result.exitCode,
        timed_out: result.timedOut,
        output_truncated: result.truncated,
        output_bytes: result.output.length,
        output_sha256: crypto.createHash("sha256").update(result.output).digest("hex"),
        duration_ms: result.durationMs,
        launch_error: Boolean(result.launchError),
      });
      const status = result.timedOut
        ? `TIMED OUT after ${guard.commands[params.command_id].timeout_seconds} s (no exit code)`
        : `exit code ${result.exitCode}`;
      const note = result.truncated ? "\n[output truncated by AIDO at the configured cap]" : "";
      return {
        content: [{ type: "text", text: `command '${params.command_id}': ${status}\n${text}${note}` }],
        details: { exitCode: result.exitCode, timedOut: result.timedOut, truncated: result.truncated },
      };
    },
  };
}

export default function aidoGuard(pi) {
  const file = process.env.AIDO_AGENT_POLICY_FILE;
  if (!file) throw new Error("AIDO guard: AIDO_AGENT_POLICY_FILE is not set");
  const guard = new Guard(loadPolicy(file));
  guard.audit({ event: "guard_loaded", guard_version: GUARD_VERSION, policy_sha256: guard.policy._sha256, role: guard.policy.role });
  if (Object.keys(guard.commands).length > 0 && guard.allowedTools.has(COMMAND_TOOL)) {
    pi.registerTool(commandToolDefinition(guard));
  }
  pi.on("tool_call", async (event) => guard.decide(event.toolName, event.input));
}

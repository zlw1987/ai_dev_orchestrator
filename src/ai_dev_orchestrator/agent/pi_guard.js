// AIDO agent-session guard extension for the Pi coding-agent harness (P1-AGENT-1).
//
// AIDO writes a policy JSON file and launches Pi with
//   --no-extensions -e <this file>   and   AIDO_AGENT_POLICY_FILE=<policy>
// This extension then:
//   * blocks every tool call whose tool is not in the policy's allow-list;
//   * blocks read/ls/grep/find outside the session workspace root;
//   * blocks edit/write unless the path is EXACTLY one of the authorized
//     editable files (repo-relative, as proven by AIDO from the Git index),
//     or (policy v2, P1-DAILY-1) a NEW file inside the authorized create
//     scope that is not a tracked file and not a cache location;
//   * registers ONE custom tool, `aido_run_command`, which runs only a
//     policy-named command profile: a fixed argv, shell=false, cwd = workspace
//     root, a minimal environment built from an AIDO-supplied NAME allow-list,
//     a timeout and an output cap. A profile with `parameters` (policy v2)
//     also accepts a bounded list of arguments of ONE fixed kind (pytest node
//     ids under authorized prefixes, or dotted module ids under authorized
//     prefixes) and exactly allow-listed flags, validated before launch;
//   * enforces a tool-call budget and a command-run budget (block + terminate);
//   * (v3, R-DAILY-1) records, for every ALLOWED edit/write, the tool's actual
//     result (Pi's `tool_result` isError) and the SHA-256 of the bytes the
//     target held when the tool finished, so AIDO can tell a file the
//     implementer's own tool really produced from one a command generated or
//     changed afterwards. `aido_run_command` is a sequential tool, so Pi never
//     runs a command concurrently with an edit/write of the same batch;
//   * (v4, P1-AUTOPLAN-1) refuses a parameterized command run with fewer
//     non-flag arguments than the profile's `min_args` (an argument-less run
//     of a test profile is the whole suite);
//   * (v5, P1-DAILY-RELIABILITY GA-1) describes such a command as requiring
//     its targets (it said "optional args ... no args = the full command"),
//     and its refusals say "target", not "test target", since a module-id
//     command need not be a test. Wording only: what is allowed or refused is
//     exactly v4's;
//   * (v6, WS-1 Workspace Mode) accepts the create-scope entry "" as the whole
//     workspace, and refuses creating anything under a directory named in the
//     policy's `create_excluded_dir_names` (always .git in Workspace Mode) or
//     with a base name matching one of `create_excluded_name_globs`
//     (credential, database and environment files), or inside one of
//     `create_excluded_dir_prefixes` (existing workspace directories the
//     snapshot left out, e.g. an ignored build or environment directory).
//     Policies without these fields decide exactly as v5;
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

export const GUARD_VERSION = "aido-pi-guard.v7";

const PATH_READ_TOOLS = new Set(["read", "ls", "grep", "find"]);
const PATH_WRITE_TOOLS = new Set(["edit", "write"]);
export const COMMAND_TOOL = "aido_run_command";

export function loadPolicy(file) {
  const raw = fs.readFileSync(file, "utf8");
  const policy = JSON.parse(raw);
  if (policy.schema !== "aido-agent-guard-policy.v1" && policy.schema !== "aido-agent-guard-policy.v2") {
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

const IGNORED_NAMES = new Set(["__pycache__", ".pytest_cache"]);
const IS_WINDOWS = process.platform === "win32";
const fold = (p) => (IS_WINDOWS ? p.toLowerCase() : p);
const underEntry = (rel, entry) => (entry === "" ? true : entry.endsWith("/") ? rel.startsWith(entry) : rel === entry);
// A simple glob (only * and ?) as a whole-string, case-insensitive regular expression.
const globRegex = (glob) => new RegExp("^" + glob.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".") + "$", "i");
const NODE_NAME = /^[A-Za-z_][A-Za-z0-9_]*(\[[A-Za-z0-9_.\-]+\])?$/;
const NODE_PATH = /^[A-Za-z0-9_.\-\/]+$/;
const DOTTED = /^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$/;

export class Guard {
  constructor(policy) {
    this.policy = policy;
    this.root = canonicalize(policy.workspace_root);
    if (this.root === null) throw new Error("AIDO guard: workspace root does not exist");
    this.allowedTools = new Set(policy.allowed_tools);
    this.editable = new Set(policy.editable_paths);
    this.createPaths = policy.create_paths || [];
    this.createProtected = new Set((policy.create_protected_paths || []).map(fold));
    this.createExcludedDirs = new Set((policy.create_excluded_dir_names || []).map((n) => n.toLowerCase()));
    this.createExcludedNames = (policy.create_excluded_name_globs || []).map(globRegex);
    this.createAllowedSuffixes = (policy.create_allowed_template_suffixes || []).map((s) => s.toLowerCase());
    this.createExcludedPrefixes = (policy.create_excluded_dir_prefixes || []).map(fold);
    this.commands = policy.commands || {};
    // v7 (WS-A18): optional whole-computer READ access for read/ls only.
    const ext = policy.external_read || null;
    this.external = ext === null ? null : {
      dirs: new Set((ext.excluded_dir_names || []).map((n) => n.toLowerCase())),
      names: (ext.excluded_name_globs || []).map(globRegex),
      templates: (ext.allowed_template_suffixes || []).map((s) => s.toLowerCase()),
      denied: (ext.denied_prefixes || []).map((p) => canonicalize(p)).filter((p) => p !== null).map(fold),
    };
    this.toolCalls = 0;
    this.commandRuns = 0;
    this.seq = 0;
    // toolCallId -> repo-relative path of an ALLOWED edit/write awaiting its result.
    this.pendingWrites = new Map();
  }

  // v7: why a read/ls OUTSIDE the workspace is refused, or null when the
  // policy grants whole-computer read access and nothing excludes this path.
  externalReadRefusal(toolName, canonical) {
    if (this.external === null) return "path is outside the authorized workspace";
    if (canonical === null || !fs.existsSync(canonical)) return "path is outside the workspace and does not exist";
    if (toolName !== "read" && toolName !== "ls") return `${toolName} is limited to the workspace (outside it only read and ls)`;
    const f = fold(canonical);
    for (const d of this.external.denied) {
      if (f === d || f.startsWith(d.endsWith(path.sep) ? d : d + path.sep)) return "path is in a protected location (credential store, browser profile or AIDO's home)";
    }
    const parts = canonical.split(/[\\/]+/).filter((x) => x.length > 0);
    for (const part of parts.slice(0, -1)) {
      if (this.external.dirs.has(part.toLowerCase())) return `path is under an excluded directory (${part})`;
    }
    const name = (parts[parts.length - 1] || "").toLowerCase();
    if (this.external.dirs.has(name)) return `path is an excluded directory (${name})`;
    if (!this.external.templates.some((s) => name.endsWith(s)) && this.external.names.some((re) => re.test(name))) {
      return "path has an excluded name (credentials, keys, databases, environments)";
    }
    return null;
  }

  audit(record) {
    this.seq += 1;
    const line = JSON.stringify({ seq: this.seq, ts: new Date().toISOString(), ...record }) + "\n";
    if (this.policy.audit_log_path) fs.appendFileSync(this.policy.audit_log_path, line, "utf8");
  }

  // Returns undefined to allow, or {block, reason, terminate} to block.
  decide(toolName, input, toolCallId) {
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
      const canonical = resolveToolPath(raw, this.root);
      const rel = relativeInside(this.root, canonical);
      if (rel === null) {
        const why = this.externalReadRefusal(toolName, canonical);
        if (why !== null) return block(why);
        this.audit({ ...base, decision: "allowed", path: canonical, external: true });
        return undefined;
      }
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
      const op = this.editable.has(rel) ? "modify" : this.mayCreate(rel) ? "create_scope" : null;
      if (op !== null) {
        const id = typeof toolCallId === "string" && toolCallId.length > 0 ? toolCallId : null;
        if (id !== null) this.pendingWrites.set(id, rel);
        this.audit({ ...base, decision: "allowed", path: rel, op, tool_call_id: id });
        return undefined;
      }
      const why = this.createPaths.some((e) => underEntry(rel, e))
        ? (this.excludedName(rel)
          ? `'${rel}' is Git metadata or an excluded name (credentials, databases, environments); it cannot be changed or created`
          : `'${rel}' is an existing tracked file or a cache location; it is not editable and cannot be created over`)
        : `'${rel}' is not one of the authorized editable files and not inside the authorized create scope`;
      return block(why, false, { path: rel });
    }
    if (toolName === COMMAND_TOOL) {
      const id = input && input.command_id;
      if (typeof id !== "string" || !Object.prototype.hasOwnProperty.call(this.commands, id)) {
        return block("unknown command id");
      }
      const args = input.args === undefined || input.args === null ? [] : input.args;
      const argError = this.validateArgs(id, args);
      if (argError !== null) {
        return block(`command '${id}': ${argError}`, false, { command_id: id, args: Array.isArray(args) ? args.slice(0, 20).map(String) : String(args) });
      }
      if (this.commandRuns >= this.policy.max_command_runs) {
        return block("command-run budget exhausted for this session", true, { command_id: id });
      }
      this.commandRuns += 1;
      this.audit({ ...base, decision: "allowed", command_id: id, args, command_run: this.commandRuns });
      return undefined;
    }
    return block(`tool '${toolName}' has no AIDO path policy`);
  }

  // Pi's `tool_result` for an allowed edit/write: record whether the tool
  // reported an error and what the target holds now. Only a result that can
  // be matched to an allowed call by its toolCallId is recorded; anything AIDO
  // cannot match leaves no result, which AIDO treats as "not written".
  recordResult(toolName, toolCallId, isError) {
    if (!PATH_WRITE_TOOLS.has(toolName) || typeof toolCallId !== "string" || !this.pendingWrites.has(toolCallId)) return;
    const rel = this.pendingWrites.get(toolCallId);
    this.pendingWrites.delete(toolCallId);
    let sha256 = null;
    let size = null;
    try {
      const data = fs.readFileSync(path.join(this.root, ...rel.split("/")));
      sha256 = crypto.createHash("sha256").update(data).digest("hex");
      size = data.length;
    } catch {}
    this.audit({ event: "write_result", tool: toolName, path: rel, tool_call_id: toolCallId, is_error: Boolean(isError), sha256, size });
  }

  excludedName(rel) {
    const parts = rel.split("/");
    const name = parts[parts.length - 1].toLowerCase();
    return parts.some((p) => this.createExcludedDirs.has(p.toLowerCase()))
      || this.createExcludedPrefixes.some((d) => fold(rel).startsWith(d))
      || (!this.createAllowedSuffixes.some((s) => name.endsWith(s)) && this.createExcludedNames.some((re) => re.test(name)));
  }

  mayCreate(rel) {
    if (!this.createPaths.some((e) => underEntry(rel, e))) return false;
    if (this.createProtected.has(fold(rel))) return false;
    if (rel.endsWith(".pyc") || rel.split("/").some((p) => IGNORED_NAMES.has(p))) return false;
    const parts = rel.split("/");
    if (this.createExcludedPrefixes.some((d) => fold(rel).startsWith(d))) return false;
    if (parts.slice(0, -1).some((p) => this.createExcludedDirs.has(p.toLowerCase()))) return false;
    const name = parts[parts.length - 1].toLowerCase();
    if (this.createExcludedDirs.has(name)) return false;
    if (!this.createAllowedSuffixes.some((s) => name.endsWith(s)) && this.createExcludedNames.some((re) => re.test(name))) return false;
    return true;
  }

  // Returns null when `args` is acceptable for command `id`, else the reason.
  validateArgs(id, args) {
    const spec = this.commands[id].parameters;
    if (!Array.isArray(args)) return "args must be a list of strings";
    const minArgs = spec && Number.isInteger(spec.min_args) ? spec.min_args : 0;
    if (args.length === 0) {
      if (minArgs > 0) return `needs at least ${minArgs} target argument(s); running it without one is not authorized (use a specific ${spec.kind === "pytest_node" ? "test file or test id" : "module or test id"})`;
      return null;
    }
    if (!spec) return "this command accepts no arguments";
    if (args.length > spec.max_args) return `at most ${spec.max_args} arguments`;
    for (const a of args) {
      if (typeof a !== "string" || a.length === 0 || a.length > 300 || /[\u0000-\u001f]/.test(a)) {
        return "each argument must be a non-empty single-line string";
      }
      if (a.startsWith("-")) {
        if (!(spec.allowed_flags || []).includes(a)) return `flag '${a}' is not authorized`;
        continue;
      }
      const err = spec.kind === "pytest_node" ? this.checkNodeId(a, spec.prefixes) : this.checkModuleId(a, spec.prefixes);
      if (err !== null) return `argument '${a}': ${err}`;
    }
    const targets = args.filter((a) => !a.startsWith("-")).length;
    if (targets < minArgs) return `needs at least ${minArgs} target argument(s), not only flags`;
    return null;
  }

  checkNodeId(arg, prefixes) {
    const parts = arg.split("::");
    let p = parts[0];
    const names = parts.slice(1);
    if (names.length > 3 || names.some((n) => !NODE_NAME.test(n))) return "test names must be plain identifiers";
    if (p.endsWith("/")) p = p.slice(0, -1);
    if (!NODE_PATH.test(p) || p.startsWith("/") || p.split("/").some((s) => s === "" || s === "." || s === "..")) {
      return "must be a plain repo-relative path";
    }
    if (!prefixes.some((e) => (e.endsWith("/") ? (p + "/").startsWith(e) : p === e))) return "is outside the authorized test paths";
    const rel = relativeInside(this.root, canonicalize(path.resolve(this.root, p)));
    if (rel === null || fold(rel) !== fold(p)) return "is outside the workspace or not a plain path";
    let st;
    try { st = fs.statSync(path.resolve(this.root, p)); } catch { return "does not exist"; }
    if (st.isDirectory()) {
      if (names.length > 0) return "a test name needs a .py file";
      return null;
    }
    if (!st.isFile() || !p.endsWith(".py")) return "must be a .py file or a directory";
    return null;
  }

  checkModuleId(arg, prefixes) {
    if (arg.length > 200 || !DOTTED.test(arg)) return "must be a dotted module or test id";
    const ok = prefixes.some((e) => (e.endsWith(".") ? arg.startsWith(e) || arg === e.slice(0, -1) : arg === e || arg.startsWith(e + ".")));
    return ok ? null : "is outside the authorized module prefixes";
  }

  childEnv() {
    const env = {};
    for (const name of this.policy.child_env_names || []) {
      if (process.env[name] !== undefined) env[name] = process.env[name];
    }
    return env;
  }

  runCommand(commandId, signal, args = []) {
    const profile = this.commands[commandId];
    const argv = profile.argv.concat(args);
    const started = Date.now();
    return new Promise((resolve) => {
      const chunks = [];
      let total = 0;
      let truncated = false;
      let timedOut = false;
      let settled = false;
      let child;
      try {
        child = spawn(argv[0], argv.slice(1), {
          cwd: this.root,
          env: this.childEnv(),
          shell: false,
          windowsHide: true,
          stdio: ["ignore", "pipe", "pipe"],
        });
      } catch (err) {
        resolve({ exitCode: null, output: Buffer.from(`launch failed: ${err.message}`), truncated: false, timedOut: false, durationMs: 0, launchError: true, argv });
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
        resolve({ exitCode: timedOut ? null : code, output: Buffer.concat(chunks), truncated, timedOut, durationMs: Date.now() - started, launchError, argv });
      };
      child.on("error", (err) => { chunks.push(Buffer.from(`launch failed: ${err.message}`)); finish(null, true); });
      child.on("close", (code) => finish(code, false));
    });
  }
}

export function commandToolDefinition(guard) {
  const ids = Object.keys(guard.commands);
  const describe = (id) => {
    const c = guard.commands[id];
    const s = c.parameters;
    if (!s) return `${id}: ${c.description} (no arguments)`;
    const what = s.kind === "pytest_node"
      ? "pytest node ids (path[::Class][::test]) under " + s.prefixes.join(", ")
      : "dotted module/test ids under " + s.prefixes.join(", ");
    const flags = (s.allowed_flags || []).length ? `; flags ${s.allowed_flags.join(" ")}` : "";
    const minArgs = Number.isInteger(s.min_args) ? s.min_args : 0;
    if (minArgs > 0) {
      // Same wording as AIDO's own description (session.command_descriptions).
      return `${id}: ${c.description} (requires at least ${minArgs} and up to ${s.max_args} args: ${what}${flags}; at least ${minArgs} must be a target, not a flag; running it without one is refused)`;
    }
    return `${id}: ${c.description} (optional args: up to ${s.max_args} ${what}${flags}; no args = the full command)`;
  };
  const listing = ids.map(describe).join("; ");
  const maxArgs = Math.max(0, ...ids.map((id) => (guard.commands[id].parameters ? guard.commands[id].parameters.max_args : 0)));
  const properties = { command_id: { type: "string", enum: ids, description: "Which authorized command to run" } };
  if (maxArgs > 0) {
    properties.args = {
      type: "array",
      items: { type: "string" },
      maxItems: maxArgs,
      description: "Optional extra arguments, only for commands that accept them (see the command list); validated by AIDO",
    };
  }
  return {
    name: COMMAND_TOOL,
    label: "Run authorized command",
    // Never concurrently with an edit/write (R-DAILY-1): Pi runs the whole
    // batch sequentially when it contains a sequential tool.
    executionMode: "sequential",
    description:
      "Run ONE AIDO-authorized project command by its id, in the workspace root, and return its exit code and output. " +
      "There is no shell and no other command can be run. Available command ids: " + listing,
    promptSnippet: "Run an AIDO-authorized project command (tests, checks) by id",
    promptGuidelines: [
      "Use aido_run_command to run the project's authorized commands, for example its test suite; arbitrary shell commands are not available.",
    ],
    parameters: {
      type: "object",
      properties,
      required: ["command_id"],
      additionalProperties: false,
    },
    async execute(toolCallId, params, signal) {
      const args = params.args === undefined || params.args === null ? [] : params.args;
      const argError = guard.validateArgs(params.command_id, args);
      if (argError !== null) {
        guard.audit({ event: "command_refused", command_id: params.command_id, reason: argError });
        return { content: [{ type: "text", text: `AIDO policy: command '${params.command_id}': ${argError}` }], details: { refused: true } };
      }
      const result = await guard.runCommand(params.command_id, signal, args);
      const text = result.output.toString("utf8");
      guard.audit({
        event: "command_result",
        command_id: params.command_id,
        argv: result.argv,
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
  pi.on("tool_call", async (event) => guard.decide(event.toolName, event.input, event.toolCallId));
  pi.on("tool_result", async (event) => {
    guard.recordResult(event.toolName, event.toolCallId, event.isError);
    return undefined;
  });
}

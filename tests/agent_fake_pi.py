"""A scripted stand-in for ``node <pi cli.js>`` used by the P1-AGENT-1 tests.

AIDO launches ``[harness.node_executable, harness.pi_cli_js, *pi_args]``. The
tests configure ``node_executable = sys.executable`` and ``pi_cli_js`` = this
file, so the production launch, environment, stdin, supervision and event
parsing all run for real; only the agent's behavior is scripted.

The scenario lives next to this copy of the script as ``scenario.json``:

    {"implementer": [step, step, ...], "reviewer": [step, ...]}

Each invocation consumes the next step for its role (counted in
``counter-<role>.txt``). A step may contain:

    writes:      {relative path: new text}   applied in cwd (the session copy),
                 each with an "allowed write" guard audit record and, as the
                 real v3 guard records after Pi's tool_result, a successful
                 "write_result" with the SHA-256 of the bytes written
    failed_writes: [relative path, ...]      an ALLOWED write whose tool then
                 failed: "allowed" + "write_result" is_error true, no file
    blocked_writes: [relative path, ...]     a write the guard BLOCKED (outside
                 the scope): a "blocked" tool_call audit record with the path,
                 nothing written (P1-AUTOPLAN-1 scope requests)
    generate:    {relative path: text}       written WITHOUT an audit record
                 (a file a command generated, or changed after a write;
                 applied after ``writes`` and ``failed_writes``)
    deletes:     [relative path, ...]        removed WITHOUT an audit record (as a
                 command could; the file tools cannot delete), applied last
    final_text:  last assistant message text
    stop:        last assistant stopReason (default "stop")
    sleep:       seconds to sleep before emitting anything (stall simulation)
    no_guard:    true -> do not write the guard_loaded audit record
    exit_code:   process exit code (default 0)
    echo_key:    true -> print the API key to stderr and into an event
    terminate:   true -> record a guard "terminate" block in the audit log
    leak:        true -> write the key and base URL into a Pi session file and
                 stderr, before any ``sleep``; "truncated" -> the same, ending in
                 a cut UTF-8 sequence (as a process killed while writing leaves it)

Every invocation appends an observation record (argv, env names, stdin,
models.json) to ``observations.jsonl`` next to this script.
"""

import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    args = sys.argv[1:]

    def opt(name):
        return args[args.index(name) + 1] if name in args else None

    policy_file = os.environ["AIDO_AGENT_POLICY_FILE"]
    raw_policy = open(policy_file, "rb").read()
    policy = json.loads(raw_policy)
    role = policy["role"]
    counter = HERE / f"counter-{role}.txt"
    index = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(index + 1))
    scenario = json.loads((HERE / "scenario.json").read_text(encoding="utf-8"))
    steps = scenario.get(role, [])
    step = steps[min(index, len(steps) - 1)] if steps else {}
    stdin_text = sys.stdin.read()
    agent_dir = Path(opt("--agent-dir"))
    with open(HERE / "observations.jsonl", "a", encoding="utf-8") as obs:
        obs.write(json.dumps({
            "role": role,
            "index": index,
            "argv": args,
            "env_names": sorted(os.environ),
            "key_value_matches": os.environ.get("AIDO_LITELLM_API_KEY") == "test-key-123456",
            # WS-A10/A11 tests: which (test) key this role's process received.
            "key_value": os.environ.get("AIDO_LITELLM_API_KEY"),
            "stdin": stdin_text,
            "models_json": (agent_dir / "models.json").read_text(encoding="utf-8"),
            "settings_json": (agent_dir / "settings.json").read_text(encoding="utf-8"),
            "cwd": os.getcwd(),
        }) + "\n")

    audit = policy["audit_log_path"]

    def write_audit(record):
        with open(audit, "a", encoding="utf-8") as h:
            h.write(json.dumps(record) + "\n")

    if not step.get("no_guard"):
        write_audit({"seq": 1, "event": "guard_loaded", "policy_sha256": hashlib.sha256(raw_policy).hexdigest(), "role": role})
    session_dir = Path(opt("--session-dir"))
    session_dir.mkdir(parents=True, exist_ok=True)
    if step.get("leak"):
        models = json.loads((agent_dir / "models.json").read_text(encoding="utf-8"))
        url = next(iter(models["providers"].values()))["baseUrl"]
        leaked = json.dumps({"key": os.environ["AIDO_LITELLM_API_KEY"], "url": url}).encode("utf-8") + b"\n"
        if step["leak"] == "truncated":
            leaked += b"\xe2\x82"
        (session_dir / f"leak-{index}.jsonl").write_bytes(leaked)
        sys.stderr.buffer.write(leaked)
        sys.stderr.buffer.flush()
    if step.get("sleep"):
        time.sleep(step["sleep"])

    continued = opt("--session")
    if continued:
        session_id = Path(continued).name.split("_", 1)[1].rsplit(".", 1)[0]
    else:
        session_id = str(uuid.uuid4())
        (session_dir / f"20260101T000000_{session_id}.jsonl").write_text("{}\n", encoding="utf-8")

    def emit(event):
        sys.stdout.write(json.dumps(event) + "\n")
        sys.stdout.flush()

    if step.get("echo_key"):
        sys.stderr.write("debug key=" + os.environ.get("AIDO_LITELLM_API_KEY", "") + "\n")
    emit({"type": "session", "version": 3, "id": session_id, "cwd": os.getcwd()})
    emit({"type": "agent_start"})
    emit({"type": "turn_start"})
    for n, (rel, text) in enumerate((step.get("writes") or {}).items()):
        target = Path(os.getcwd(), *rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="")
        # As the real guard records an allowed write (P1-DAILY-1 reads it to
        # tell the agent's own new files from generated ones).
        call_id = f"call_w{n}"
        write_audit({"seq": 10 + n, "event": "tool_call", "tool": "write", "decision": "allowed", "path": rel,
                     "tool_call_id": call_id})
        data = target.read_bytes()
        write_audit({"seq": 10 + n, "event": "write_result", "tool": "write", "path": rel, "tool_call_id": call_id,
                     "is_error": False, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
        emit({"type": "tool_execution_start", "toolName": "write", "args": {"path": rel}})
        emit({"type": "tool_execution_end", "toolName": "write", "isError": False, "result": {}})
    for n, rel in enumerate(step.get("failed_writes") or []):
        # Allowed by the guard, but the tool itself failed (e.g. an edit of a
        # file that does not exist): nothing written.
        call_id = f"call_f{n}"
        write_audit({"seq": 50 + n, "event": "tool_call", "tool": "edit", "decision": "allowed", "path": rel,
                     "op": "create_scope", "tool_call_id": call_id})
        write_audit({"seq": 50 + n, "event": "write_result", "tool": "edit", "path": rel, "tool_call_id": call_id,
                     "is_error": True, "sha256": None, "size": None})
        emit({"type": "tool_execution_start", "toolName": "edit", "args": {"path": rel}})
        emit({"type": "tool_execution_end", "toolName": "edit", "isError": True, "result": {}})
    for n, rel in enumerate(step.get("blocked_writes") or []):
        write_audit({"seq": 70 + n, "event": "tool_call", "tool": "write", "decision": "blocked", "path": rel,
                     "reason": f"'{rel}' is not one of the authorized editable files", "terminate": False})
        emit({"type": "tool_execution_start", "toolName": "write", "args": {"path": rel}})
        emit({"type": "tool_execution_end", "toolName": "write", "isError": True,
              "result": {"content": [{"type": "text", "text": "AIDO policy: not authorized"}]}})
    for rel, text in (step.get("generate") or {}).items():
        # A file that appears WITHOUT the agent's write tool (as a command would
        # generate it): no audit record.
        target = Path(os.getcwd(), *rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="")
    for rel in step.get("deletes") or []:
        Path(os.getcwd(), *rel.split("/")).unlink()
    if step.get("terminate"):
        write_audit({"seq": 2, "event": "tool_call", "decision": "blocked", "terminate": True, "reason": "budget"})
    message = {
        "role": "assistant",
        "content": [{"type": "text", "text": step.get("final_text", "Done.")}],
        "stopReason": step.get("stop", "stop"),
        "usage": {"input": 100, "output": 20},
    }
    if step.get("stop") == "error":
        message["errorMessage"] = "upstream failure at http://example.invalid/v1"
    if step.get("echo_key"):
        message["errorMessage"] = "key " + os.environ.get("AIDO_LITELLM_API_KEY", "")
    emit({"type": "message_end", "message": message})
    emit({"type": "turn_end"})
    emit({"type": "agent_end", "willRetry": False})
    emit({"type": "agent_settled", "aborted": False})
    return int(step.get("exit_code", 0))


if __name__ == "__main__":
    sys.exit(main())

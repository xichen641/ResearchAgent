"""Check local Codex login and subscription readiness without starting a model turn.

Synchronized from ResearchAgentDesign/tools/check_codex_login.py:
- Read-only probe: never starts a thread/turn, never mutates ~/.codex/config.toml.
- Zero PII output: never prints email, userId, accountId, workspaceName, tokens, or raw paths.
- Protocol negotiation: checks `account/read` and `account/rateLimits/read`.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from typing import Any

MAX_LINE_BYTES = 256 * 1024
PROBE_TIMEOUT_SECONDS = 15


class JsonRpcMethodError(RuntimeError):
    def __init__(self, code: int | None, message: str):
        super().__init__(message)
        self.code = code


def send_rpc(
    proc: subprocess.Popen[bytes],
    req_id: int | None,
    method: str,
    params: dict[str, Any] | None,
) -> dict[str, Any] | None:
    assert proc.stdin is not None
    assert proc.stdout is not None
    payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        payload["params"] = params
    if req_id is not None:
        payload["id"] = req_id
    proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
    proc.stdin.flush()
    if req_id is None:
        return None

    while True:
        raw_line = proc.stdout.readline(MAX_LINE_BYTES + 1)
        if not raw_line:
            raise ValueError(f"EOF waiting for response to {method}")
        if len(raw_line) > MAX_LINE_BYTES:
            raise ValueError(f"Oversized JSON-RPC line for {method}")
        reply = json.loads(raw_line.decode("utf-8", errors="replace"))
        if reply.get("id") != req_id or "method" in reply:
            continue
        if "error" in reply and reply["error"] is not None:
            err = reply["error"] if isinstance(reply["error"], dict) else {}
            raise JsonRpcMethodError(err.get("code"), str(err.get("message", "RPC error")))
        result = reply.get("result")
        if not isinstance(result, dict):
            raise ValueError(f"Non-object result for {method}")
        return result


def stop_process(proc: subprocess.Popen[bytes]) -> None:
    try:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
    except OSError:
        pass
    if proc.poll() is not None:
        return
    try:
        proc.wait(timeout=1.5)
        return
    except subprocess.TimeoutExpired:
        pass
    proc.terminate()
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2.0)


def sanitize_plan_type(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()[:32]
    return None


def infer_from_account_read(result: dict[str, Any]) -> tuple[str, str | None]:
    account = result.get("account")
    if account is None:
        status = "signed_out" if result.get("requiresOpenaiAuth") else "unknown"
        return status, None
    if isinstance(account, dict):
        acc_type = account.get("type")
        mapped = {
            "chatgpt": "chatgpt",
            "apiKey": "api_key",
            "amazonBedrock": "other",
            "gcp": "other",
        }.get(acc_type, "other")
        plan_type = sanitize_plan_type(account.get("planType")) if mapped == "chatgpt" else None
        return mapped, plan_type
    return "unknown", None


def infer_from_rate_limits(result: dict[str, Any]) -> tuple[str | None, bool | None]:
    rate_limits = result.get("rateLimits")
    plan_type = None
    if isinstance(rate_limits, dict):
        plan_type = sanitize_plan_type(rate_limits.get("planType"))
    allowed = result.get("ordinaryUsageAllowed")
    ordinary_allowed = allowed if isinstance(allowed, bool) else None
    return plan_type, ordinary_allowed


def read_cli_version(executable: str) -> str | None:
    try:
        completed = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        first = (completed.stdout or "").strip().splitlines()
        return first[0][:64] if first else None
    except (OSError, subprocess.SubprocessError):
        return None


def check(executable: str, current_home: bool) -> dict[str, Any]:
    env = os.environ.copy()
    if not current_home:
        env.pop("CODEX_HOME", None)
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN"):
        env.pop(name, None)

    popen_kwargs: dict[str, Any] = {}
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    with tempfile.TemporaryDirectory(prefix="xixi-login-") as cwd:
        proc = subprocess.Popen(
            [executable, "app-server", "--listen", "stdio://"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=cwd,
            env=env,
            **popen_kwargs,
        )
        timed_out = threading.Event()

        def _on_timeout() -> None:
            timed_out.set()
            proc.kill()

        timer = threading.Timer(PROBE_TIMEOUT_SECONDS, _on_timeout)
        timer.start()
        try:
            send_rpc(
                proc,
                1,
                "initialize",
                {"clientInfo": {"name": "xixi_login_check", "version": "0.2.0"}},
            )
            send_rpc(proc, None, "initialized", {})

            methods_used: list[str] = []
            login_method = "unknown"
            plan_type: str | None = None
            ordinary_usage_allowed: bool | None = None

            try:
                acc_res = send_rpc(proc, 2, "account/read", {"refreshToken": False})
                if acc_res is not None:
                    methods_used.append("account/read")
                    login_method, plan_type = infer_from_account_read(acc_res)
            except JsonRpcMethodError as exc:
                if exc.code != -32601:
                    raise

            try:
                rl_res = send_rpc(proc, 3, "account/rateLimits/read", None)
                if rl_res is not None:
                    methods_used.append("account/rateLimits/read")
                    rl_plan, ordinary_usage_allowed = infer_from_rate_limits(rl_res)
                    if plan_type is None and rl_plan is not None:
                        plan_type = rl_plan
                    if login_method == "unknown" and rl_plan is not None:
                        login_method = "chatgpt"
            except JsonRpcMethodError:
                if not methods_used:
                    raise

            if timed_out.is_set():
                raise TimeoutError("Codex probe timed out")

            return {
                "ok": True,
                "cli_version": read_cli_version(executable),
                "login_method": login_method,
                "plan_type": plan_type,
                "ordinary_usage_allowed": ordinary_usage_allowed,
                "methods_used": methods_used,
            }
        finally:
            timer.cancel()
            stop_process(proc)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current-home", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    exe = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if not exe:
        print(json.dumps({"ok": False, "error": "codex_not_found"}) if args.json else "codex_not_found")
        return 2

    try:
        report = check(str(Path(exe).resolve()), args.current_home)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, TimeoutError, JsonRpcMethodError):
        print(json.dumps({"ok": False, "error": "codex_check_failed"}) if args.json else "codex_check_failed")
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print("login_method:", report["login_method"])
    return 0 if report["login_method"] == "chatgpt" else 1


if __name__ == "__main__":
    raise SystemExit(main())

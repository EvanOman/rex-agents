"""Black-box CLI test suite for the standalone Blood rex-agents binary."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
FAKE_REX = REPO / "tests" / "fixtures" / "fake_rex.py"
CONVERSATION = "11111111-2222-4333-8444-555555555555"
OTHER = "99999999-2222-4333-8444-555555555555"


def _iso(offset_seconds: float = 0.0) -> str:
    return (
        (datetime.now(UTC) + timedelta(seconds=offset_seconds))
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def default_quota_payload() -> dict[str, Any]:
    fetched = _iso(-60)
    return {
        "generated_at": _iso(0),
        "services": {
            "claude": {
                "label": "Claude Code",
                "status": "ok",
                "windows": [
                    {
                        "window": "5h",
                        "label": "5hr",
                        "used_pct": 10.0,
                        "remaining_pct": 90.0,
                        "resets_at": _iso(3 * 3600),
                        "expired": False,
                        "resets_in_seconds": 3 * 3600,
                        "resets_in": "3h",
                    }
                ],
                "freshness": {"fetched_at": fetched, "age_seconds": 60, "stale": False, "last_error": None},
            },
            "codex": {
                "label": "Codex",
                "status": "ok",
                "windows": [
                    {
                        "window": "weekly",
                        "label": "Weekly",
                        "used_pct": 10.0,
                        "remaining_pct": 90.0,
                        "resets_at": _iso(6 * 86400 + 20 * 3600),
                        "expired": False,
                        "resets_in_seconds": 6 * 86400 + 20 * 3600,
                        "resets_in": "6d 20h",
                    }
                ],
                "freshness": {"fetched_at": fetched, "age_seconds": 60, "stale": False, "last_error": None},
            },
            "agy": {
                "label": "AGY",
                "status": "ok",
                "groups": [
                    {
                        "name": "Gemini Models",
                        "label": "AGY (Gemini)",
                        "windows": [
                            {
                                "window": "5h",
                                "label": "5hr",
                                "used_pct": 48.0,
                                "remaining_pct": 52.0,
                                "resets_at": _iso(1200),
                                "group": "AGY (Gemini)",
                                "expired": False,
                                "resets_in_seconds": 1200,
                                "resets_in": "20m",
                            },
                            {
                                "window": "weekly",
                                "label": "Weekly",
                                "used_pct": 77.0,
                                "remaining_pct": 23.0,
                                "resets_at": _iso(97200),
                                "group": "AGY (Gemini)",
                                "expired": False,
                                "resets_in_seconds": 97200,
                                "resets_in": "1d 3h",
                            },
                        ],
                    }
                ],
                "windows": [],
                "freshness": {"fetched_at": fetched, "age_seconds": 60, "stale": False, "last_error": None},
            },
        },
    }


@pytest.fixture(scope="session")
def binary() -> Path:
    if env_bin := os.environ.get("REX_AGENTS_BIN"):
        return Path(env_bin)
    built = REPO / "rex-agents"
    if not built.exists():
        pytest.skip("build ./rex-agents first with `make build`")
    return built


class World:
    def __init__(self, root: Path, binary: Path) -> None:
        self.root = root
        self.binary = binary
        self.home = root / "home"
        self.proc = root / "proc"
        self.state = root / "state"
        self.home.mkdir()
        self.proc.mkdir()
        shutil.copy(FAKE_REX, root / "rex")
        (root / "rex").chmod(0o755)
        self.quota_script = root / "quota-hook"
        self.set_quota(default_quota_payload())
        self.config_file = root / "config.json"
        self.set_config({})
        self.data: dict[str, Any] = {
            "panes": {},
            "pastes": [],
            "keys": [],
            "typed": [],
            "closed": [],
            "launches": {},
        }
        self.write()

    def write(self) -> None:
        (self.root / "world.json").write_text(json.dumps(self.data), encoding="utf-8")

    def read(self) -> dict[str, Any]:
        self.data = json.loads((self.root / "world.json").read_text(encoding="utf-8"))
        return self.data

    def set_quota(self, payload: dict[str, Any] | None, *, exit_code: int = 0) -> None:
        if payload is None:
            body = f"#!/bin/sh\necho 'quota backend down' >&2\nexit {exit_code or 1}\n"
        else:
            rendered = json.dumps(payload)
            body = f"#!/usr/bin/env python3\nimport sys\nprint({rendered!r})\nsys.exit({exit_code})\n"
        self.quota_script.write_text(body, encoding="utf-8")
        self.quota_script.chmod(0o755)

    def set_config(self, cfg: dict[str, Any]) -> None:
        self.config_file.write_text(json.dumps(cfg), encoding="utf-8")

    def transcript(self, harness: str, conversation: str = CONVERSATION) -> Path:
        paths = {
            "agy": f".gemini/antigravity-cli/brain/{conversation}/.system_generated/logs/transcript_full.jsonl",
            "claude": f".claude/projects/demo/{conversation}.jsonl",
            "codex": f".codex/sessions/2026/06/01/rollout-2026-06-01-{conversation}.jsonl",
        }
        return self.home / paths[harness]

    def say(self, harness: str, conversation: str, *rows: dict[str, Any]) -> None:
        path = self.transcript(harness, conversation)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.writelines(json.dumps(row) + "\n" for row in rows)

    def process(
        self,
        pid: int,
        harness: str = "agy",
        conversation: str = CONVERSATION,
        env: str = "",
        argv: tuple[str, ...] = (),
    ) -> None:
        root = self.proc / str(pid)
        (root / "fd").mkdir(parents=True, exist_ok=True)
        args = [harness, "--model", "test-model", *argv]
        if harness == "codex" and not argv:
            args += ["resume", conversation]
        (root / "cmdline").write_bytes(b"\0".join(a.encode() for a in args) + b"\0")
        (root / "stat").write_text(f"{pid} (agent) S 1 1 1 {pid} 1 " + "0 " * 13 + "777 0", encoding="utf-8")
        cwd_link = root / "cwd"
        if not cwd_link.exists():
            cwd_link.symlink_to(self.home)
        (root / "environ").write_bytes(b"HOME=" + bytes(self.home) + b"\0" + env.encode())
        if harness == "agy" and conversation:
            (root / "fd" / "3").symlink_to(f"/tmp/presence/{conversation}.lock")
        if harness == "claude" and conversation:
            saved = {"pid": pid, "procStart": "777", "sessionId": conversation}
            sp = self.home / ".claude" / "sessions" / f"{pid}.json"
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_text(json.dumps(saved), encoding="utf-8")
        if conversation:
            tp = self.transcript(harness, conversation)
            tp.parent.mkdir(parents=True, exist_ok=True)
            tp.touch()

    def add(self, label: str = "worker", pid: int = 101, state: str = "idle", **extra: Any) -> str:
        harness = extra.pop("harness", "agy")
        conversation = extra.pop("conversation", CONVERSATION)
        argv = extra.pop("argv", ())
        block = f"block:abcdef{pid}"
        self.process(pid, harness, conversation, f"REX_BLOCK={block}\0", argv=argv)
        self.read()["panes"][block] = {
            "label": label,
            "window": f"window:{pid}",
            "pid": pid,
            "harness": harness,
            "state": state,
            "conversation": conversation,
            "draft": "",
            "queue": [],
            **extra,
        }
        self.write()
        return block

    def run(self, *args: str, stdin: str = "", code: int = 0) -> dict[str, Any]:
        cmd = [
            str(self.binary),
            *args,
            "--json",
            f"--rex-bin={self.root / 'rex'}",
            f"--quota-bin={self.quota_script}",
            f"--config={self.config_file}",
            f"--state-dir={self.state}",
            f"--home={self.home}",
            f"--proc={self.proc}",
        ]
        env = {k: v for k, v in os.environ.items() if k not in ("REX_BLOCK", "REX_SESSION", "REX_AGENTS_CONFIG")}
        env["REX_BLOCK"] = "block:self"
        done = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=30, env=env, check=False)
        assert done.returncode == code, done.stdout + done.stderr
        assert done.stdout.count("\n") == 1 and done.stderr == ""
        payload = json.loads(done.stdout)
        assert payload["schema"] == "rex-agents/v1"
        assert payload["ok"] is (code == 0)
        return payload

    def run_plain(self, *args: str, stdin: str = "", code: int = 0) -> tuple[str, str]:
        cmd = [
            str(self.binary),
            *args,
            f"--rex-bin={self.root / 'rex'}",
            f"--quota-bin={self.quota_script}",
            f"--config={self.config_file}",
            f"--state-dir={self.state}",
            f"--home={self.home}",
            f"--proc={self.proc}",
        ]
        env = {k: v for k, v in os.environ.items() if k not in ("REX_BLOCK", "REX_SESSION", "REX_AGENTS_CONFIG")}
        env["REX_BLOCK"] = "block:self"
        done = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=30, env=env, check=False)
        assert done.returncode == code, done.stdout + done.stderr
        return done.stdout, done.stderr


@pytest.fixture
def world(tmp_path: Path, binary: Path) -> World:
    return World(tmp_path, binary)


def test_status_discovery_verified_vs_inferred_and_last_flag_model(world: World) -> None:
    world.add("agy-override", 101, harness="agy", state="working", argv=("--model", "gemini-4-neon-high", "--model", "gemini-4-neon-xhigh"))
    world.add("codex-worker", 102, harness="codex", state="idle")
    world.add("claude-stale", 103, harness="claude", state="idle", owner=9999)

    out = world.run("status")
    by_win = {a["window"]["label"]: a for a in out["agents"]}
    assert by_win["agy-override"]["state"] == "running"
    assert by_win["agy-override"]["conversation_id"]["confidence"] == "verified"
    assert by_win["agy-override"]["model"]["value"] == "gemini-4-neon-xhigh"
    assert by_win["codex-worker"]["conversation_id"]["confidence"] == "inferred"
    assert by_win["claude-stale"]["state"] == "unknown"
    assert by_win["claude-stale"]["state_evidence"] == "stale_program_status"


def test_send_safety_interlocks_dim_suggestion_idempotency_and_delivery_proof(world: World) -> None:
    # 1. Approval prompt is refused.
    world.add("approval-pane", 101, state="blocked", kind="permission")
    err = world.run("send", "approval-pane", "yes", code=3)["error"]
    assert err["code"] == "awaiting_user" and "hint" in err

    # 2. Unsent user draft is refused; dim ghost suggestion is treated as empty.
    world.add("draft-pane", 102, state="idle", draft="half typed message")
    assert world.run("send", "draft-pane", "hello", code=3)["error"]["code"] == "draft_present"

    world.add("ghost-pane", 103, state="idle", dim_suggestion="Try asking about tests", conversation=OTHER)
    dry = world.run("send", "ghost-pane", "run smoke check", "--dry-run")
    assert dry["outcome"] == "dry_run"
    assert "dim suggestion" in dry["input_box"]

    # 3. Bracketed paste off is refused.
    world.add("raw-pane", 104, state="idle", bracketed=False)
    assert world.run("send", "raw-pane", "hello", code=3)["error"]["code"] == "paste_unsafe"

    # 4. Real verified send + idempotent repeat via --key.
    sent = world.run("send", "ghost-pane", "run smoke check", "--key", "k1", "--verify-timeout", "2")
    assert sent["outcome"] == "accepted" and sent["evidence"] == "transcript"
    dup = world.run("send", "ghost-pane", "run smoke check", "--key", "k1", "--verify-timeout", "2")
    assert dup["duplicate"] is True and dup["outcome"] == "accepted"
    assert len(world.read()["pastes"]) == 1
    assert world.run("send", "ghost-pane", "different text", "--key", "k1", code=3)["error"]["code"] == "key_reused"


def test_configurable_profiles_exact_model_dispatch_and_quota_routing(world: World) -> None:
    world.set_config(
        {
            "aliases": {
                "codex-default": {"provider": "codex", "command": "codex -c check_for_update_on_startup=false", "default_model": "gpt-6.3-astra"},
                "agy-default": {"provider": "agy", "command": "agy", "default_model": "gemini-4-neon-high", "quota_group": "AGY (Gemini)"},
            },
            "model_shortcuts": {
                "frontier": {"provider": "codex", "model": "gpt-6.3-astra"},
                "balanced": {"provider": "codex", "model": "gpt-6.2-sol"},
                "gemini-frontier": {
                    "provider": "agy",
                    "model_prefix": "gemini-4-neon",
                    "default_effort": "high",
                    "efforts": ["low", "medium", "high", "xhigh"],
                    "quota_group": "AGY (Gemini)",
                },
            },
        }
    )

    # Auto-route picks AGY (under pace) over Codex (over pace) and dispatches configured default model.
    auto = world.run("route")
    assert auto["selected"]["alias"] == "agy-default"
    assert auto["selected"]["model"] == "gemini-4-neon-high"
    assert auto["selected"]["launch_command"] == "agy --model gemini-4-neon-high"

    # Explicit overrides dispatch exact CLI flags (zero silent substitution).
    frontier = world.run("route", "--prefer", "frontier", "--effort", "high")
    assert frontier["selected"]["launch_command"] == "codex -c check_for_update_on_startup=false -m gpt-6.3-astra -c model_reasoning_effort=high"

    balanced = world.run("route", "--prefer", "balanced", "--effort", "medium")
    assert balanced["selected"]["launch_command"] == "codex -c check_for_update_on_startup=false -m gpt-6.2-sol -c model_reasoning_effort=medium"

    gem_xh = world.run("route", "--prefer", "gemini-frontier", "--effort", "xhigh")
    assert gem_xh["selected"]["launch_command"] == "agy --model gemini-4-neon-xhigh --effort xhigh"

    # Invalid effort rejected cleanly (exit 2).
    assert world.run("route", "--prefer", "frontier", "--effort", "max", code=2)["error"]["code"] == "usage"

    # Exhausted quota NEVER blocks launch.
    payload = default_quota_payload()
    payload["services"]["agy"]["groups"][0]["windows"][0].update({"used_pct": 100.0, "remaining_pct": 0.0})
    world.set_quota(payload)
    world.add("existing", 101)
    dry_launch = world.run("launch", "--name", "Next", "--cwd", str(world.home), "--dry-run")
    assert dry_launch["outcome"] == "dry_run" and dry_launch["alias"] == "codex-default"
    assert dry_launch["model_dispatch"]["dispatched_model"] == "gpt-6.3-astra"


def test_handoff_acknowledges_and_stops_idle_source(world: World) -> None:
    world.add("src-agent", 101, state="idle")
    world.process(900, harness="agy", conversation=OTHER, env="REX_BLOCK=block:new900\0", argv=("--model", "gemini-4-neon-high"))
    world.read()["launches"] = {"pid": 900, "harness": "agy", "shell": False}
    world.write()

    done = world.run(
        "handoff",
        "src-agent",
        "--alias",
        "agy",
        "--model",
        "gemini-4-neon-high",
        "--name",
        "next-agent",
        "--brief-file",
        "-",
        "--stop-source",
        "--ready-timeout",
        "10",
        "--ack-timeout",
        "5",
        stdin="Finish the audit cleanly.",
    )
    assert done["outcome"] == "acknowledged"
    assert done["stop_source"] == "stopped"
    assert done["model_dispatch"]["matched"] is True
    assert world.read()["closed"] == ["block:abcdef101"]


def test_usage_attribution_and_single_1h_column(world: World) -> None:
    recent = _iso(-300)
    c1 = "11111111-1111-4111-8111-111111111111"
    c2 = "22222222-2222-4222-8222-222222222222"
    world.add("agy-heavy", 201, state="working", harness="agy", conversation=c1, session="alpha-peers", session_id="session:alpha")
    world.say("agy", c1, {"type": "PLANNER_RESPONSE", "created_at": recent, "model": "gemini-4-neon-high", "input_tokens": 20000, "output_tokens": 8000, "cache_read_tokens": 100000})
    world.add("codex-heavy", 202, state="working", harness="codex", conversation=c2, session="alpha-peers", session_id="session:alpha")
    world.say(
        "codex",
        c2,
        {"type": "token_usage_record", "timestamp": recent, "payload": {"usage": {"input_tokens": 80000, "cached_input_tokens": 75000, "cache_write_input_tokens": 0, "output_tokens": 3000, "reasoning_output_tokens": 500}}},
    )

    out = world.run("usage", "--window", "5h")
    by_win = {a["window"]: a for a in out["agents"]}
    assert by_win["agy-heavy"]["measured_tokens"]["output_tokens"] == 8000
    assert by_win["codex-heavy"]["measured_tokens"]["uncached_input_tokens"] == 5000
    assert out["groups"][0]["session"] == "alpha-peers"
    assert out["groups"][0]["is_swarm"] is True
    assert world.read()["closed"] == []

    plain_1h, _ = world.run_plain("usage", "--window", "1h")
    for line in plain_1h.splitlines():
        assert line.count("1h:") <= 1, line


def test_snapshot_and_portable_recover_workflow(world: World) -> None:
    world.add("keep-me", 301, harness="agy", conversation=CONVERSATION)
    world.add("lost-tab", 302, harness="codex", conversation=OTHER)
    snap = world.run("snapshot")
    assert snap["outcome"] == "saved" and snap["count"] == 2

    # Simulate losing `lost-tab` (e.g. after OOM/restart).
    data = world.read()
    del data["panes"]["block:abcdef302"]
    world.write()

    rec_dry = world.run("recover", "--revive", "--dry-run")
    assert rec_dry["outcome"] == "dry_run" and rec_dry["missing_count"] == 1
    assert rec_dry["missing"][0]["window"] == "lost-tab"
    assert f"resume {OTHER}" in rec_dry["missing"][0]["resume_command"]

    rec_live = world.run("recover", "--revive")
    assert rec_live["outcome"] == "revived" and len(rec_live["revived"]) == 1
    assert any(f"resume {OTHER}" in cmd for cmd in world.read()["typed"])

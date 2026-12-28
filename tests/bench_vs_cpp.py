#!/usr/bin/env python3
"""Paired ABBA startup, memory, throughput, and output-parity benchmark.

Compares the compiled Blood binary against an optional C++23 reference binary on
identical synthetic fixtures (no live Rex server or private files).
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import statistics
import subprocess
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
FAKE_REX = REPO / "tests" / "fixtures" / "fake_rex.py"


def _iso(offset_seconds: float = 0.0) -> str:
    return (
        (datetime.now(UTC) + timedelta(seconds=offset_seconds))
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def build_synthetic_world(root: Path, n_agents: int = 20, rows_per_agent: int = 100) -> dict[str, Any]:
    home = root / "home"
    proc = root / "proc"
    state = root / "state"
    home.mkdir()
    proc.mkdir()
    state.mkdir()
    shutil.copy(FAKE_REX, root / "rex")
    (root / "rex").chmod(0o755)

    quota_payload = {
        "generated_at": _iso(0),
        "services": {
            "claude": {
                "label": "Claude Code",
                "status": "ok",
                "windows": [{"window": "5h", "label": "5hr", "used_pct": 8.0, "remaining_pct": 92.0, "resets_at": _iso(10800), "expired": False, "resets_in_seconds": 10800, "resets_in": "3h"}],
                "freshness": {"fetched_at": _iso(-30), "age_seconds": 30, "stale": False, "last_error": None},
            },
            "codex": {
                "label": "Codex",
                "status": "ok",
                "windows": [{"window": "weekly", "label": "Weekly", "used_pct": 12.0, "remaining_pct": 88.0, "resets_at": _iso(590000), "expired": False, "resets_in_seconds": 590000, "resets_in": "6d 19h"}],
                "freshness": {"fetched_at": _iso(-30), "age_seconds": 30, "stale": False, "last_error": None},
            },
            "agy": {
                "label": "AGY",
                "status": "ok",
                "groups": [
                    {
                        "name": "Gemini Models",
                        "label": "AGY (Gemini)",
                        "windows": [
                            {"window": "5h", "label": "5hr", "used_pct": 45.0, "remaining_pct": 55.0, "resets_at": _iso(1800), "group": "AGY (Gemini)", "expired": False, "resets_in_seconds": 1800, "resets_in": "30m"},
                            {"window": "weekly", "label": "Weekly", "used_pct": 75.0, "remaining_pct": 25.0, "resets_at": _iso(96000), "group": "AGY (Gemini)", "expired": False, "resets_in_seconds": 96000, "resets_in": "1d 2h"},
                        ],
                    }
                ],
                "windows": [],
                "freshness": {"fetched_at": _iso(-30), "age_seconds": 30, "stale": False, "last_error": None},
            },
        },
    }
    quota_script = root / "quota-hook"
    quota_script.write_text(
        f"#!/usr/bin/env python3\nprint({json.dumps(quota_payload)!r})\n", encoding="utf-8"
    )
    quota_script.chmod(0o755)

    panes: dict[str, Any] = {}
    recent = _iso(-600)
    harnesses = ("agy", "codex", "claude")
    for idx in range(n_agents):
        pid = 1000 + idx
        h = harnesses[idx % 3]
        cid = f"{idx + 1:08x}-2222-4333-8444-555555555555"
        block = f"block:bench{pid:04d}"
        pdir = proc / str(pid)
        (pdir / "fd").mkdir(parents=True)
        argv = [h, "--model", f"model-{h}"]
        if h == "codex":
            argv += ["resume", cid]
        (pdir / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        (pdir / "stat").write_text(f"{pid} ({h}) S 1 1 1 {pid} 1 " + "0 " * 13 + "777 0", encoding="utf-8")
        (pdir / "cwd").symlink_to(home)
        (pdir / "environ").write_bytes(b"HOME=" + bytes(home) + b"\0REX_BLOCK=" + block.encode() + b"\0")
        if h == "agy":
            (pdir / "fd" / "3").symlink_to(f"/tmp/presence/{cid}.lock")
            tp = home / f".gemini/antigravity-cli/brain/{cid}/.system_generated/logs/transcript_full.jsonl"
            tp.parent.mkdir(parents=True, exist_ok=True)
            row = json.dumps({"type": "PLANNER_RESPONSE", "created_at": recent, "model": "model-agy", "input_tokens": 1200, "output_tokens": 300, "cache_read_tokens": 5000})
            tp.write_text((row + "\n") * rows_per_agent, encoding="utf-8")
        elif h == "codex":
            tp = home / f".codex/sessions/2026/06/01/rollout-2026-06-01-{cid}.jsonl"
            tp.parent.mkdir(parents=True, exist_ok=True)
            row = json.dumps({"type": "token_usage_record", "timestamp": recent, "payload": {"usage": {"input_tokens": 11200, "cached_input_tokens": 10000, "cache_write_input_tokens": 0, "output_tokens": 300, "reasoning_output_tokens": 50}}})
            tp.write_text((row + "\n") * rows_per_agent, encoding="utf-8")
        else:
            sp = home / f".claude/sessions/{pid}.json"
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_text(json.dumps({"pid": pid, "procStart": "777", "sessionId": cid}), encoding="utf-8")
            tp = home / f".claude/projects/demo/{cid}.jsonl"
            tp.parent.mkdir(parents=True, exist_ok=True)
            lines = [
                json.dumps({"type": "assistant", "timestamp": recent, "requestId": f"req_{idx}_{r}", "message": {"id": f"m_{idx}_{r}", "model": "model-claude", "usage": {"input_tokens": 1200, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 5000, "output_tokens": 300}}})
                for r in range(rows_per_agent)
            ]
            tp.write_text("\n".join(lines) + "\n", encoding="utf-8")

        panes[block] = {
            "label": f"worker-{idx:02d}",
            "window": f"window:{pid}",
            "pid": pid,
            "harness": h,
            "state": "working" if idx % 2 == 0 else "idle",
            "conversation": cid,
            "draft": "",
            "queue": [],
            "session": f"swarm-{idx % 3}-peers",
            "session_id": f"session:s{idx % 3}",
        }

    (root / "world.json").write_text(
        json.dumps({"panes": panes, "pastes": [], "keys": [], "typed": [], "closed": [], "launches": {}}),
        encoding="utf-8",
    )
    return {"root": root, "home": home, "proc": proc, "state": state, "rex": root / "rex", "quota": quota_script}


def time_cmd(cmd: list[str], env: dict[str, str], runs: int) -> tuple[float, int, str]:
    times_ms: list[float] = []
    rss_kb = 0
    last_out = ""
    for _ in range(2):
        subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
    for _ in range(runs):
        t0 = time.perf_counter()
        done = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
        times_ms.append((time.perf_counter() - t0) * 1000.0)
        last_out = done.stdout
    # Measure single-run peak RSS via /usr/bin/time -f %M if available.
    if shutil.which("/usr/bin/time"):
        r = subprocess.run(["/usr/bin/time", "-f", "%M", *cmd], env=env, capture_output=True, text=True, check=True)
        try:
            rss_kb = int(r.stderr.strip().splitlines()[-1])
        except ValueError:
            rss_kb = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return statistics.median(times_ms), rss_kb, last_out


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark Blood rex-agents vs optional C++ reference binary.")
    parser.add_argument("--blood-bin", default=str(REPO / "rex-agents"))
    parser.add_argument("--cpp-bin", default=None)
    parser.add_argument("--runs", type=int, default=7)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="rex-agents-bench-") as tmp:
        w = build_synthetic_world(Path(tmp))
        env = {k: v for k, v in os.environ.items() if k not in ("REX_BLOCK", "REX_SESSION", "REX_AGENTS_CONFIG")}
        env["REX_BLOCK"] = "block:self"
        blood_common = [
            f"--rex-bin={w['rex']}",
            f"--quota-bin={w['quota']}",
            f"--state-dir={w['state']}",
            f"--home={w['home']}",
            f"--proc={w['proc']}",
        ]
        cpp_common = [
            f"--rex-bin={w['rex']}",
            f"--agent-usage-bin={w['quota']}",
            f"--state-dir={w['state']}",
            f"--home={w['home']}",
            f"--proc={w['proc']}",
        ]

        workloads = [
            ("startup_help", ["--help"], False),
            ("route_cached", ["route", "--json"], True),
            ("status_20panes", ["status", "--json"], True),
            ("usage_20panes_2krows", ["usage", "--window", "5h", "--json"], True),
        ]

        results: dict[str, Any] = {}
        for name, sub, use_common in workloads:
            b_cmd = [args.blood_bin, *sub, *(blood_common if use_common else [])]
            b_ms, b_rss, b_out = time_cmd(b_cmd, env, args.runs)
            entry: dict[str, Any] = {"blood_ms": round(b_ms, 2), "blood_rss_kb": b_rss}
            if args.cpp_bin:
                c_cmd = [args.cpp_bin, *sub, *(cpp_common if use_common else [])]
                c_ms, c_rss, c_out = time_cmd(c_cmd, env, args.runs)
                entry["cpp_ms"] = round(c_ms, 2)
                entry["cpp_rss_kb"] = c_rss
                if name == "route_cached":
                    bj, cj = json.loads(b_out), json.loads(c_out)
                    entry["parity_ok"] = bj["selected"]["harness"] == cj["selected"]["harness"] and bj["quota"]["binding_window"] == cj["quota"]["binding_window"]
                elif name == "status_20panes":
                    bj, cj = json.loads(b_out), json.loads(c_out)
                    entry["parity_ok"] = len(bj["agents"]) == len(cj["agents"]) == 20
                elif name == "usage_20panes_2krows":
                    bj, cj = json.loads(b_out), json.loads(c_out)
                    b_tot = sum(a["measured_tokens"]["output_tokens"] for a in bj["agents"])
                    c_tot = sum(a["measured_tokens"]["output_tokens"] for a in cj["agents"])
                    b_in = sum(a["measured_tokens"]["uncached_input_tokens"] for a in bj["agents"])
                    c_in = sum(a["measured_tokens"]["uncached_input_tokens"] for a in cj["agents"])
                    entry["parity_ok"] = (b_tot == c_tot) and (b_in == c_in)
                    entry["measured_output_tokens"] = b_tot
                    entry["measured_uncached_in_tokens"] = b_in
            results[name] = entry
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()

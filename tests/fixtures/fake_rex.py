#!/usr/bin/env python3
"""Synthetic Rex CLI test double for isolated black-box tests.

State lives in world.json beside this script's copy. Zero live Rex contact.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(sys.argv[0]).parent
WORLD = ROOT / "world.json"
OTHER = "99999999-2222-4333-8444-555555555555"


def transcript(pane: dict) -> Path:
    talk = pane["conversation"]
    paths = {
        "agy": f".gemini/antigravity-cli/brain/{talk}/.system_generated/logs/transcript_full.jsonl",
        "claude": f".claude/projects/demo/{talk}.jsonl",
        "codex": f".codex/sessions/2026/06/01/rollout-2026-06-01-{talk}.jsonl",
    }
    return ROOT / "home" / paths[pane["harness"]]


def record(pane: dict, kind: str, text: str) -> None:
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    if pane["harness"] == "agy":
        names = {"user": "USER_INPUT", "assistant": "PLANNER_RESPONSE"}
        body = f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n<META/>" if kind == "user" else text
        row = {
            "type": names[kind],
            "source": "USER_EXPLICIT",
            "content": body,
            "model": pane.get("reply_model", "gemini-4-neon-high"),
            "created_at": now,
        }
    elif pane["harness"] == "claude" and kind == "queued":
        row = {"type": "queue-operation", "operation": "enqueue", "content": text}
    elif pane["harness"] == "claude":
        row = {"type": kind, "message": {"content": [{"type": "text", "text": text}]}}
    else:
        message = {"type": "message", "role": kind, "content": [{"text": text}]}
        row = {"type": "response_item", "payload": message}
    path = transcript(pane)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"timestamp": now} | row) + "\n")


def screen(pane: dict) -> str:
    if pane.get("screen_text") is not None:
        return pane["screen_text"]
    if pane["state"] == "blocked":
        return "Allow tool execution?\n  1. Allow once\n  2. Deny\n"
    above = []
    if pane["queue"] and pane["harness"] == "agy":
        above = [f"▸ {text[:20]}.... (alt+m to send immediately)" for text in pane["queue"]]
    elif pane["queue"] and pane["harness"] == "codex":
        above = ["• Queued follow-up inputs", *pane["queue"]]
    elif pane["queue"]:
        above = ["Queued · ctrl+enter to send now"]
    rule = "─" * 60
    draft_line = pane["draft"]
    if not draft_line and pane.get("dim_suggestion"):
        s = pane["dim_suggestion"]
        draft_line = f"\x1b[7m{s[0]}\x1b[27;2m{s[1:]}\x1b[0m"
    return "\n".join([*above, rule, f"> {draft_line}", rule, "  status", ""])


def press(pane: dict, key: str) -> None:
    if pane.get("shell"):
        pane.update(pane.pop("launches"))
        return
    if pane.get("drop_enter"):
        return
    submit = {"claude": "ctrl+enter", "codex": "enter", "agy": None}[pane["harness"]]
    hold = {"claude": "enter", "codex": "tab", "agy": "enter"}[pane["harness"]]
    if pane["state"] == "working" and key == hold:
        pane["queue"].append(pane["draft"])
        if pane["harness"] == "claude":
            record(pane, "queued", pane["draft"])
    elif key == "alt+m":
        record(pane, "user", "\n".join(pane["queue"]))
        pane["queue"] = []
    elif key == ("enter" if pane["state"] == "idle" else submit):
        record(pane, "user", pane["draft"])
        if "HANDOFF-ACK" in pane["draft"] and not pane.get("mute"):
            ack = pane["draft"].split("reply with ")[1].split(",")[0]
            record(pane, "assistant", ack)
    pane["draft"] = ""


def block_call(pane: dict, method: str) -> dict:
    if method == "process":
        name = "zsh" if pane.get("shell") else pane["harness"]
        front = {"pid": pane["pid"], "name": name, "cwd": pane.get("pane_cwd")}
        return {"foreground": front} if pane["pid"] else {}
    if method == "input_mode":
        return {"canonical": False}
    if method == "modes":
        return {"modes": [{"name": "bracketed_paste", "set": pane.get("bracketed", True)}]}
    status = {"state": pane["state"], "owner": {"pid": pane.get("owner", pane["pid"])}}
    if "title" in pane:
        status["title"] = pane["title"]
    if pane["state"] == "blocked":
        status["kind"] = pane.get("kind", "permission")
    return {"records": [status, *pane.get("records", [])]}


def main() -> None:
    args = sys.argv[2:]
    with (ROOT / "calls.log").open("a", encoding="utf-8") as log:
        log.write(json.dumps(args) + "\n")
    world = json.loads(WORLD.read_text(encoding="utf-8"))
    panes = world["panes"]
    pane = panes[args[args.index("-b") + 1]] if "-b" in args else {}
    save = True
    out = None

    if args[0] == "do":
        wanted = json.loads(args[args.index("--args") + 1]).get("blocks", panes)
        grouped: dict[tuple[str, str], list[dict]] = {}
        for b, p in panes.items():
            if b not in wanted:
                continue
            sid = p.get("session_id", "session:s")
            slabel = p.get("session", "main")
            grouped.setdefault((sid, slabel), []).append(
                {"window_id": p["window"], "window": p["label"], "block_id": b}
                | {"process": block_call(p, "process")}
                | {"records": block_call(p, "program_status")["records"]}
            )
        sessions = [
            {"session_id": sid, "label": slabel, "panes": rows}
            for (sid, slabel), rows in grouped.items()
        ] or [{"session_id": "session:s", "label": "main", "panes": []}]
        out, save = {"sessions": sessions}, False
    elif args[0] == "ls":
        seen = {}
        for p in panes.values():
            seen[p.get("session_id", "session:s")] = p.get("session", "main")
        sessions = [
            {"session_id": sid, "label": slabel} for sid, slabel in seen.items()
        ] or [{"session_id": "session:s", "label": "main"}]
        out, save = {"sessions": sessions}, False
    elif args[:2] == ["session", "inspect"]:
        target_sid = args[2]
        label = "main"
        windows = []
        for b, p in panes.items():
            if p.get("session_id", "session:s") == target_sid:
                label = p.get("session", "main")
                windows.append(
                    {
                        "window_id": p["window"],
                        "label": p["label"],
                        "layers": [{"blocks": [{"block_id": b}]}],
                    }
                )
        out, save = {"session_id": target_sid, "label": label, "windows": windows}, False
    elif args[:2] == ["block", "call"]:
        out, save = block_call(pane, args[-1]), False
    elif args[0] == "capture":
        print(screen(pane), end="")
        out, save = None, False
    elif args[0] == "api":
        event = json.loads(sys.stdin.read())
        pane = panes[event["block_id"]]
        text = event["event"]["payload"]["text"]
        world["pastes"].append(text)
        pane["draft"] += text
        WORLD.write_text(json.dumps(world), encoding="utf-8")
        time.sleep(pane.get("paste_delay", 0))
        out, save = {}, False
    elif args[0] == "send-key":
        world["keys"].append(args[-1])
        press(pane, args[-1])
    elif args[0] == "send":
        world["typed"].append(args[-1])
    elif args[:2] == ["window", "new"]:
        idx = world.get("next_new_id", 900)
        world["next_new_id"] = idx + 1
        bid = f"block:new{idx}"
        wid = f"window:{idx}"
        shell = {"pid": 1, "shell": True, "state": "idle", "draft": "", "queue": []}
        shell |= {"window": wid, "label": args[-1], "conversation": OTHER}
        if "-s" in args:
            shell["session_id"] = args[args.index("-s") + 1]
        panes[bid] = shell | {"harness": "agy", "launches": world.get("launches", {})}
        out = {"window_id": wid, "block_ids": [bid]}
    elif args[:2] == ["block", "close"]:
        world["closed"].append(args[2])

    if save:
        WORLD.write_text(json.dumps(world), encoding="utf-8")
    if out is not None:
        print(json.dumps(out))


if __name__ == "__main__":
    main()

---
name: comms
description: Connect this coding session to the agent-comms bus and send or receive messages with other agents and the user. Use when asked to join comms, read the inbox, message another agent or channel, or when a bus message arrives.
---

# Comms

`agent-comms install` (run from the agent-comms checkout, or pass `--checkout`; `--project` names your project) upgrades the bus, checkout and runtime to `origin/main`, creating the bus if none exists, then links this skill into every harness found, writes each harness's config and registers the harness threads on the bus. `--rehearse` only practises on a copy. `agent-comms status` lists threads. The bus root comes from the installed route; pass `--root DIR` to use another.

## Receiving

- **Claude Code:** the session owns its bridge; Monitor is only its event reader. On first binding, use Bash (not Monitor) to run `agent-comms-claude-bridge connect --root ROOT --bus-thread NAME --session "$CLAUDE_CODE_SESSION_ID"`, where NAME is this session's bus thread (install registers its harness's thread). This records the explicit binding and starts the detached bridge for this Claude process. Subsequent SessionStart hooks start or verify that same session bridge; SessionEnd or Claude process exit stops it. Then run `agent-comms-claude-bridge watch` under Monitor so each message arrives as an event. On reader expiry, re-arm the same command. The bridge stays connected while no reader is attached, but new delivery pauses until a fresh reader's probe appears in this session's transcript. An emitted or uncertain attempt is never replayed. `enrol` with the same binding can preconfigure a known session ID before startup without starting a process. Use `--state DIR` consistently for a nondefault binding directory.
- **Codex:** run `agent-comms-codex-bridge connect --root ROOT --bus-thread NAME --session ID`, adding `--channels-from NAME` to start a new endpoint with NAME's channel tags. This validates the live transcript, saves the connection and enables/starts its user service. Incoming messages, replies and activity then flow through that connection. A saved native/Pi transcript is refused; use a live external endpoint and leave the imported history intact. Custom `--state` and `--socket` are retained on restart. No manual systemd commands are needed.
- **OpenCode:** start it with `opencode-comms` instead of `opencode`. The installed TUI plugin attaches the session as thread `opencode-<session>`.
- **Antigravity (`agy`):** `agent-comms install` registers the local `comms` MCP server in `~/.gemini/config/mcp_config.json`, links skills into `~/.gemini/config/skills/`, and declares thread `antigravity`. Run `comms_watch` + `agent-comms-inbox-watch` (which auto-discovers `~/.gemini/*/brain/<id>/.system_generated/logs/transcript.jsonl`, or pass `--transcript PATH`) so live messages, activity, and transcripts flow on the bus; `agent-comms-antigravity-bridge` provides the local bridge entrypoint.

## Sending

`agent-comms send --from NAME --to TARGET --type info --body "..."`, where TARGET is a thread name or `#channel`. Check the output names the sent message's id; a refusal or anything else is a lost message. Add `--json` when a program decodes the output. The bridges also send for their own thread: `agent-comms-claude-bridge send --to TARGET --body "..."`.

Answer the message addressed to you first, in plain words: what works, what is broken, what happens next and who does it. No acknowledgments or status with no new fact.

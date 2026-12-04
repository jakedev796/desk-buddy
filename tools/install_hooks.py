"""Hook Claude Code up to Lump.

    python3 tools/install_hooks.py                      # ~/.claude/settings.json
    python3 tools/install_hooks.py --config-dir ~/.claude-work   # a second Claude Code config
    python3 tools/install_hooks.py --uninstall

Adds one small async hook per Claude Code event that matters to Lump. Each hook POSTs the event's
JSON to the bridge on 127.0.0.1:47823 and never blocks or fails Claude Code. It also installs the
status line (tools/statusline.sh, which feeds your usage limits to his colour) unless you already
have a status line of your own. Running it again changes nothing, unless a hook of ours is in an older
form that doesn't work here: that one is replaced. settings.json is backed up first.

On Windows Claude Code runs a hook's command in Git Bash, but in PowerShell when Git for Windows isn't
installed, and there the Mac's `curl ... || true` fails (`||` is a parse error in Windows PowerShell, `curl` is
Invoke-WebRequest), silently, since the hooks are async. So on Windows the hook is written in exec form
(`command` + `args`): Claude Code starts curl itself, no shell involved, the same with or without Git Bash.
The command is plain `curl`: with no shell, Windows finds System32\\curl.exe and a Mac finds /usr/bin/curl,
so a settings.json shared between Mac and Windows stays valid on both. On Windows an older shell-form hook
of ours is upgraded to exec form; on a Mac both forms work and are left as they are.
--noproxy: a proxy in HTTP(S)_PROXY must never see these local posts. The status line differs too:
tools/statusline.py, run by the Python that ran this script (run it with the bridge's own,
~/.desk-buddy/venv/Scripts/python.exe, so the status line survives a Python upgrade).
"""
import argparse, json, os, shutil, sys, time

IS_WIN = sys.platform == "win32"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNTIME = os.path.expanduser("~/.desk-buddy")
HOOK_CMD = ("curl -s -m 1 -o /dev/null -H 'Content-Type: application/json' "
            "--data-binary @- http://127.0.0.1:47823/hook || true")
# Windows: exec form, no shell (see the docstring). Without -o the bridge's "ok" goes to stdout, which an
# async hook's output is: ignored. A failed post (bridge down) is a non-zero exit, which Claude Code doesn't
# show for async hooks unless you turn on verbose mode. Windows 10/11 ship curl.exe in System32.
HOOK_WIN = {"command": "curl",
            "args": ["-s", "-m", "1", "--noproxy", "*", "-H", "Content-Type: application/json",
                     "--data-binary", "@-", "http://127.0.0.1:47823/hook"]}
# events without a tool name take no matcher
EVENTS = {"SessionStart": "*", "UserPromptSubmit": None, "PreToolUse": "*", "PermissionRequest": "*",
          "PostToolUse": "*", "PostToolUseFailure": "*", "Notification": "*", "Elicitation": "*",
          "Stop": None, "StopFailure": "*", "SessionEnd": "*"}
MARK = "127.0.0.1:47823/"


def our_hook(h):
    return (MARK in (h.get("command") or "") or MARK in (h.get("url") or "")
            or any(MARK in str(a) for a in (h.get("args") or [])))


def ours(group):
    return any(our_hook(h) for h in group.get("hooks", []))


def current(h):
    """Is this hook of ours in a form that works here? Exec form (args) works everywhere; the shell form only
    where a Unix shell runs it for sure (not on Windows, where it may land in PowerShell)."""
    if h.get("args"):
        return h.get("command") == HOOK_WIN["command"] and h.get("args") == HOOK_WIN["args"]
    return not IS_WIN and h.get("command") == HOOK_CMD


def new_hook(exec_form=IS_WIN):
    return {"type": "command", **(HOOK_WIN if exec_form else {"command": HOOK_CMD}), "async": True, "timeout": 5}


def upgraded(h):
    """An older hook of ours, rewritten: exec form on Windows, and wherever it was exec form already (a file
    shared with Windows), so a Mac never turns a shared file's hooks back into the shell form."""
    return new_hook(IS_WIN or bool(h.get("args")))


def windows_status_command(status_py):
    """The status line command on Windows: unquoted absolute paths with forward slashes, the one form that
    runs the same in Git Bash and PowerShell (either may run it). None if a path has a space in it."""
    exe, script = sys.executable.replace("\\", "/"), status_py.replace("\\", "/")
    if " " in exe or " " in script:
        return None
    return f"{exe} -I {script}"


def is_our_status(line, status_cmd):
    cmd = line.get("command") or ""
    if IS_WIN:
        return cmd.replace("\\", "/").endswith("/.desk-buddy/statusline.py")
    return cmd == status_cmd


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config-dir", default="~/.claude", help="Claude Code config folder (default ~/.claude)")
    ap.add_argument("--uninstall", action="store_true", help="remove Lump's hooks and status line")
    args = ap.parse_args()

    path = os.path.join(os.path.expanduser(args.config_dir), "settings.json")
    settings = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            settings = json.load(f)
        shutil.copy2(path, f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    hooks = settings.setdefault("hooks", {})
    status_src = "statusline.py" if IS_WIN else "statusline.sh"
    status_file = os.path.join(RUNTIME, status_src)
    status_cmd = windows_status_command(status_file) if IS_WIN else status_file

    changed, updated = [], []
    for event, matcher in EVENTS.items():
        groups = hooks.get(event, [])
        if args.uninstall:
            kept = [g for g in groups if not ours(g)]
            if len(kept) != len(groups):
                changed.append(event)
                if kept: hooks[event] = kept
                else: hooks.pop(event, None)
        elif not any(ours(g) for g in groups):
            group = {"hooks": [new_hook()]}
            if matcher: group = {"matcher": matcher, **group}
            hooks[event] = groups + [group]
            changed.append(event)
        else:
            # ours already: upgrade any of our hooks in an older form, in place (other hooks in the group stay)
            for g in groups:
                old = g.get("hooks", [])
                g["hooks"] = [upgraded(h) if our_hook(h) and not current(h) else h for h in old]
                if g["hooks"] != old and event not in updated:
                    updated.append(event)
    if not hooks:
        settings.pop("hooks")

    line = settings.get("statusLine") or {}
    if args.uninstall:
        if line and is_our_status(line, status_cmd):
            settings.pop("statusLine"); changed.append("statusLine")
    else:
        os.makedirs(RUNTIME, exist_ok=True)
        shutil.copy2(os.path.join(ROOT, "tools", status_src), status_file)
        if not IS_WIN:
            os.chmod(status_file, 0o755)
        if IS_WIN and not status_cmd:
            print(f"No status line added: a path has a space in it. To feed Lump your usage from CLI sessions,\n"
                  f"set your status line to run {status_file} with Python (the desktop app needs none).")
        elif not line:
            settings["statusLine"] = {"type": "command", "command": status_cmd}; changed.append("statusLine")
        elif not is_our_status(line, status_cmd):
            print(f"You already have a status line ({line.get('command')}), so it was left alone.\n"
                  f"Lump's usage colour needs {status_file} to see the status line JSON: call it from yours.")

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        # Windows keeps non-ASCII text as it was (a settings.json shared through git then only shows the hooks
        # in its diff); the Mac output stays exactly as it has always been.
        json.dump(settings, f, indent=2, **({"ensure_ascii": False} if IS_WIN else {}))
        f.write("\n")
    verb = "Removed" if args.uninstall else "Added"
    if changed: print(f"{verb}: {', '.join(changed)}")
    if updated: print(f"Updated to the current form: {', '.join(updated)}")
    if not (changed or updated): print("Nothing to change.")
    print(f"({path})")


if __name__ == "__main__":
    sys.exit(main())

"""Writes build_info.txt (git commit, '+' if uncommitted changes) so a running SayCast can say exactly which build it is."""

import subprocess


def git(*args):
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return ""


commit = git("rev-parse", "--short", "HEAD") or "unknown"
dirty = "+" if git("status", "--porcelain") else ""
with open("build_info.txt", "w") as f:
    f.write(commit + dirty)
print("build", commit + dirty)

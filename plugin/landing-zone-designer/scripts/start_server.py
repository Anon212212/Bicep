"""Start the Landing Zone Designer's MCP server from the user's checkout of the repository.

The plugin is installed into the app's plugin folder, but the server's code, the
Bicep templates and environments/ live in the user's checkout. This finds it:

  1. --repo (the plugin's "Landing zone repository" setting), then LZ_REPO,
  2. CLAUDE_PROJECT_DIR and the current folder, and their parents,
  3. the plugin's own parents (when the plugin is loaded from the checkout).

It runs gui/lzdesigner/mcp_server.py with the checkout's .venv if there is one,
else this Python. Messages go to stderr: stdout belongs to the MCP protocol.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def is_checkout(p: Path) -> bool:
    return (p / "main.bicep").is_file() and (p / "gui" / "lzdesigner" / "mcp_server.py").is_file()


def find(explicit: str) -> Path | None:
    for given in (explicit, os.environ.get("LZ_REPO", "")):
        if given.strip() and not given.startswith("${"):
            p = Path(given).expanduser().resolve()
            return p if is_checkout(p) else None
    starts = [os.environ.get("CLAUDE_PROJECT_DIR", ""), os.getcwd(), str(Path(__file__).resolve().parent)]
    for start in filter(None, starts):
        for p in [Path(start).resolve(), *Path(start).resolve().parents]:
            if is_checkout(p):
                return p
    return None


def python_for(repo: Path) -> str:
    for candidate in (repo / ".venv" / "bin" / "python", repo / ".venv" / "Scripts" / "python.exe"):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def main() -> int:
    args = sys.argv[1:]
    explicit = args[args.index("--repo") + 1] if "--repo" in args and args.index("--repo") + 1 < len(args) else ""
    repo = find(explicit)
    if repo is None:
        print("Landing Zone Designer: can't find the landing zone repository (the folder with main.bicep and gui/). "
              "Set the plugin's 'Landing zone repository' setting, or the LZ_REPO environment variable, to your "
              "checkout.", file=sys.stderr)
        return 1
    python = python_for(repo)
    check = subprocess.run([python, "-c", "import mcp.server, docx, pypdf"], capture_output=True)
    if check.returncode != 0:
        print(f"Landing Zone Designer: {python} is missing the server's packages. Run: "
              f"{python} -m pip install -r {repo / 'gui' / 'requirements.txt'}", file=sys.stderr)
        return 1
    gui = repo / "gui"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(gui), os.environ.get("PYTHONPATH", "")]))}
    cmd = [python, "-m", "lzdesigner.mcp_server"]
    if os.name == "posix":
        os.chdir(gui)
        os.execve(python, cmd, env)                      # hand stdin/stdout straight to the server
    return subprocess.run(cmd, cwd=gui, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())

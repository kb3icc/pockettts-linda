# Finding the installed pocket-tts program and its Python, apart from
# Linda's modules so that a test can use it on its own.
import ast
import os
import re
import shutil


# Where pocket-tts is when it is installed for the whole computer, and
# Linda's PATH does not have it (Linda may start before the desktop's).
SYSTEM_PLACES = [
	"/run/current-system/sw/bin/pocket-tts",
	"/etc/profiles/per-user/{user}/bin/pocket-tts",
	"/usr/local/bin/pocket-tts",
	"/usr/bin/pocket-tts",
]


def _pythonOf(head):
	"""The Python a Python program's first lines start it with, or None."""
	lines = head.split("\n", 2)
	first = lines[0]
	if not first.startswith("#!"):
		return None
	parts = first[2:].split()
	if not parts:
		return None
	if os.path.basename(parts[0]) == "env" and len(parts) > 1:
		# "#!/usr/bin/env python3" (pip on some systems)
		return shutil.which(parts[-1]) if "python" in parts[-1] else None
	if "python" in os.path.basename(parts[0]):
		return parts[0]
	if os.path.basename(parts[0]) == "sh" and len(lines) > 1:
		# pip and pipx write this when the Python's path is too long for "#!":
		#   #!/bin/sh
		#   '''exec' "/long/path/bin/python" "$0" "$@"
		match = re.match(r"""^'''exec' (?:"([^"]+)"|(\S+))""", lines[1])
		if match:
			return match.group(1) or match.group(2)
	return None


def _findPocketTts():
	"""The Python and site folders of the installed pocket-tts program, or None.

	NixOS: a shell wrapper around .pocket-tts-wrapped, which names its site
	folders. Arch and others: pip, pipx or uv, whose program names the
	Python of its own environment."""
	user = os.environ.get("USER") or os.path.basename(os.path.expanduser("~"))
	candidates = [
		shutil.which("pocket-tts"),
		os.path.expanduser("~/.local/bin/pocket-tts"),
		os.path.expanduser("~/.nix-profile/bin/pocket-tts"),
	] + [place.format(user=user) for place in SYSTEM_PLACES]
	for candidate in candidates:
		if not candidate or not os.path.exists(candidate):
			continue
		real = os.path.realpath(candidate)
		wrapped = os.path.join(os.path.dirname(real), ".pocket-tts-wrapped")
		for script in (wrapped, real):
			try:
				with open(script, "r", encoding="utf-8", errors="replace") as f:
					head = f.read(20000)
			except OSError:
				continue
			python = _pythonOf(head)
			if not python or not os.access(python, os.X_OK):
				continue
			sites = []
			match = re.search(r"site\.addsitedir\(p, k\), (\[[^\]]*\])", head)
			if match:
				sites = ast.literal_eval(match.group(1))
			return python, sites
	return None


_BOOTSTRAP = (
	"import json, runpy, site, sys\n"
	"for p in json.loads(sys.argv[1]): site.addsitedir(p)\n"
	"sys.argv = [sys.argv[2]]\n"
	"runpy.run_path(sys.argv[0], run_name='__main__')\n"
)

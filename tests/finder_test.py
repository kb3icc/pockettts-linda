"""The add-on finds pocket-tts and its Python however it was installed.

NixOS (a wrapper around .pocket-tts-wrapped), pipx and uv (a program in
~/.local/bin that names its environment's Python, or, when that path is too
long, a little shell "trampoline"), pip with "#!/usr/bin/env python3", and
programs that cannot be used. Needs nothing but Python.

usage: python3 -I finder_test.py ADDON_DIR
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(sys.argv[1], "synthDrivers", "pockettts"))
import _find  # noqa: E402

# Only the made-up programs below, not this computer's own.
_find.SYSTEM_PLACES = []

failures = []


def check(ok, what):
	print(("PASS " if ok else "FAIL ") + what, flush=True)
	if not ok:
		failures.append(what)


def write(path, text, mode=0o755):
	os.makedirs(os.path.dirname(path), exist_ok=True)
	with open(path, "w") as f:
		f.write(text)
	os.chmod(path, mode)


def fresh():
	"""A home folder and a PATH with nothing on them."""
	root = tempfile.mkdtemp(prefix="pt-find-")
	home = os.path.join(root, "home")
	os.makedirs(home)
	os.environ["HOME"] = home
	os.environ["PATH"] = os.path.join(root, "path")
	return root, home


saved = dict(os.environ)
try:
	# NixOS: the program is a shell wrapper; the Python and the site
	# folders are in .pocket-tts-wrapped beside it.
	root, home = fresh()
	py = os.path.join(root, "store", "python3.14", "bin", "python3.14")
	write(py, "#!/bin/sh\n")
	pkg = os.path.join(root, "store", "pocket-tts", "bin")
	write(os.path.join(pkg, "pocket-tts"), "#! /bin/bash -e\nexec -a \"$0\" \"" + pkg + "/.pocket-tts-wrapped\" \"$@\"\n")
	write(
		os.path.join(pkg, ".pocket-tts-wrapped"),
		f"#!{py}\n# -*- coding: utf-8 -*-\nimport sys;import site;import functools;sys.argv[0] = 'x';"
		"functools.reduce(lambda k, p: site.addsitedir(p, k), ['/s/a/site-packages','/s/b/site-packages'], site._init_pathinfo());\n",
	)
	os.makedirs(os.environ["PATH"])
	os.symlink(os.path.join(pkg, "pocket-tts"), os.path.join(os.environ["PATH"], "pocket-tts"))
	check(_find._findPocketTts() == (py, ["/s/a/site-packages", "/s/b/site-packages"]), "NixOS wrapper: Python and site folders")
	shutil.rmtree(root)

	# pipx or uv: ~/.local/bin/pocket-tts names the environment's Python.
	root, home = fresh()
	venv = os.path.join(home, ".local", "share", "pipx", "venvs", "pocket-tts")
	py = os.path.join(venv, "bin", "python")
	write(py, "#!/bin/sh\n")
	write(os.path.join(venv, "bin", "pocket-tts"), f"#!{py}\nimport sys\nfrom pocket_tts.main import cli_app\n")
	os.makedirs(os.path.join(home, ".local", "bin"))
	os.symlink(os.path.join(venv, "bin", "pocket-tts"), os.path.join(home, ".local", "bin", "pocket-tts"))
	check(_find._findPocketTts() == (py, []), "pipx in ~/.local/bin, not on PATH: the environment's Python")
	shutil.rmtree(root)

	# The same with a path too long for "#!": pip writes a trampoline.
	root, home = fresh()
	py = os.path.join(home, "a" * 60, "b" * 60, "venv", "bin", "python")
	write(py, "#!/bin/sh\n")
	write(
		os.path.join(home, ".local", "bin", "pocket-tts"),
		"#!/bin/sh\n'''exec' \"" + py + "\" \"$0\" \"$@\"\n' '''\nimport sys\n",
	)
	check(_find._findPocketTts() == (py, []), "pip's trampoline for a long path")
	shutil.rmtree(root)

	# pip with "#!/usr/bin/env python3": the python3 on PATH.
	root, home = fresh()
	py = os.path.join(os.environ["PATH"], "python3")
	write(py, "#!/bin/sh\n")
	write(os.path.join(os.environ["PATH"], "pocket-tts"), "#!/usr/bin/env python3\nimport sys\n")
	check(_find._findPocketTts() == (py, []), "#!/usr/bin/env python3")
	shutil.rmtree(root)

	# Not usable: a Python that is gone, and a program that is no Python's.
	root, home = fresh()
	write(os.path.join(home, ".local", "bin", "pocket-tts"), "#!/nonexistent/venv/bin/python\n")
	check(_find._findPocketTts() is None, "a Python that was removed is not used")
	write(os.path.join(home, ".local", "bin", "pocket-tts"), "#!/bin/bash\necho hi\n")
	check(_find._findPocketTts() is None, "a shell script that is no Python's is not used")
	os.remove(os.path.join(home, ".local", "bin", "pocket-tts"))
	check(_find._findPocketTts() is None, "nothing installed: None")
	shutil.rmtree(root)
finally:
	os.environ.clear()
	os.environ.update(saved)

print("FAILURES:", failures if failures else "none")
sys.exit(1 if failures else 0)

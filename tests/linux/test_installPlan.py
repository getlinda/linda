"""Check the configured install from a directory independent of the desktop rig."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main(meson: str, build: Path) -> None:
	class Skip(Exception):
		pass

	def run(*args: str) -> str:
		done = subprocess.run(
			[meson, *args],
			env={key: value for key, value in os.environ.items() if key != "DESTDIR"},
			capture_output=True,
			text=True,
			check=False,
		)
		if done.returncode:
			# O `meson` do PATH pode não ser o Meson de verdade (um wrapper ou
			# console script que aponta para outro interpretador): sem um CLI
			# utilizável o teste não tem o que verificar, então ele é pulado.
			output = done.stderr or done.stdout
			if "can't open file" in output or "No module named 'mesonbuild'" in output:
				raise Skip(output)
			raise RuntimeError(output)
		return done.stdout

	options = {
		option["name"]: option["value"]
		for option in json.loads(run("introspect", "--buildoptions", str(build)))
	}
	prefix = Path(options["prefix"])
	appDir = prefix / options["datadir"] / "linda"
	command = prefix / options["bindir"] / "linda"
	localeDir = prefix / options["localedir"]
	installed = set(json.loads(run("introspect", "--installed", str(build))).values())
	assert str(appDir / "linda.py") in installed
	assert str(command) in installed
	assert str(localeDir / "sq/LC_MESSAGES/linda.mo") in installed

	with tempfile.TemporaryDirectory(prefix="linda-stage-") as temporary:
		stage = Path(temporary)

		def staged(path: Path) -> Path:
			return stage / path.relative_to("/")

		privateApp = staged(appDir)
		privateApp.mkdir(parents=True)
		sentinel = privateApp / "unmanaged"
		sentinel.write_text("keep me", encoding="utf-8")
		run("install", "-C", str(build), "--no-rebuild", "--destdir", str(stage))
		assert sentinel.read_text(encoding="utf-8") == "keep me"
		assert (privateApp / "linda.py").is_file()
		assert not list(privateApp.rglob("*.pyc"))
		assert not list(privateApp.rglob("*.po"))
		assert not (privateApp / "userConfig").exists()
		assert (staged(localeDir) / "sq/LC_MESSAGES/linda.mo").stat().st_size > 0
		launcher = staged(command).read_text(encoding="utf-8")
		assert str(build) not in launcher
		assert "/.venv/" not in launcher
		hooks = (privateApp / "linuxPlatform/testHooks.py").read_text(encoding="utf-8")
		assert "LINDA_TEST_HOOKS_DIR" not in hooks


if __name__ == "__main__":
	try:
		main(sys.argv[1], Path(sys.argv[2]))
	except Exception as error:
		if type(error).__name__ == "Skip":
			print(f"staged installation skipped: {error}", file=sys.stderr)
			sys.exit(77)
		raise

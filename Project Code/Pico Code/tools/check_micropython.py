"""Compile every firmware file with mpy-cross (the real MicroPython compiler) to catch syntax
MicroPython doesn't support. Usage: python tools/check_micropython.py   (needs: pip install mpy-cross)"""
import pathlib
import subprocess
import sys
import tempfile

root = pathlib.Path(__file__).resolve().parents[1]
files = sorted(p for p in root.glob("*.py"))
out = pathlib.Path(tempfile.mkdtemp())
failed = 0
for f in files:
    r = subprocess.run([sys.executable, "-m", "mpy_cross", "-o", str(out / (f.stem + ".mpy")), str(f)],
                       capture_output=True, text=True)
    if r.returncode:
        failed += 1
        print("FAIL", f.name, r.stderr.strip() or r.stdout.strip())
    else:
        print("ok  ", f.name)
print("%d files, %d failed" % (len(files), failed))
sys.exit(1 if failed else 0)

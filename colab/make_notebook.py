"""Build colab/probe.ipynb: a self-contained notebook that runs the host probe
(harness/probe.py) on a hosted notebook machine such as Google Colab.

Usage: python3 colab/make_notebook.py

The notebook carries the harness code inside itself (a compressed archive in one
cell), so it needs nothing from the repo at run time and nothing has to be pushed
first. It is a generated file and is git-ignored; rebuild it after any code change.
"""
import base64
import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
INCLUDE = ["harness", "proxy", "docker/tc/Dockerfile", "requirements.txt"]
OUT = REPO / "colab" / "probe.ipynb"


def archive() -> bytes:
    buf = io.BytesIO()
    # mtime=0 in the gzip header as well as in each entry: the same code always
    # gives the same bytes, so the fingerprint identifies the code
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as t:
        for item in INCLUDE:
            for p in sorted([REPO / item] if (REPO / item).is_file() else (REPO / item).rglob("*")):
                if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
                    info = t.gettarinfo(str(p), arcname=str(p.relative_to(REPO)))
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    info.mtime = 0  # the same code always gives the same archive
                    with p.open("rb") as f:
                        t.addfile(info, f)
    return buf.getvalue()


def code(src: str) -> dict:
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
            "source": src.strip("\n").splitlines(keepends=True)}


def text(src: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": src.strip("\n").splitlines(keepends=True)}


def main() -> None:
    data = archive()
    digest = hashlib.sha256(data).hexdigest()
    b64 = base64.b64encode(data).decode()
    wrapped = "\n".join(b64[i:i + 100] for i in range(0, len(b64), 100))
    cells = [
        text("""
# Machine probe

Measures whether this machine can run the experiment: its CPUs and timing, how
well the delay proxy works, what request rate it sustains, and one fault-free and
one fault test run. It takes about 20 minutes.

**To run:** menu **Runtime → Run all**. Keep this tab open until the last cell
finishes. A file named `probe.tar.gz` then downloads to your computer.

Nothing here needs your Google Drive or any password.
"""),
        code(f'''
# 1. Unpack the harness code carried in this notebook.
import base64, hashlib, io, os, tarfile
ARCHIVE = """
{wrapped}
"""
raw = base64.b64decode(ARCHIVE)
assert hashlib.sha256(raw).hexdigest() == "{digest}", "the archive in this notebook is damaged"
os.makedirs("/content/mclp", exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(raw)) as t:
    t.extractall("/content/mclp")
print("code unpacked, fingerprint {digest[:16]}")
'''),
        code('''
# 2. Install etcd, build the delay proxy and create the pinned Python environment.
import shutil, subprocess, sys
os.chdir("/content/mclp")
def sh(cmd):
    print("$", cmd, flush=True)
    subprocess.run(cmd, shell=True, check=True)
sh(f"{sys.executable} -m harness.procsetup")
if not shutil.which("uv"):
    try:
        sh(f"{sys.executable} -m pip install -q uv")
    except subprocess.CalledProcessError:  # a system Python that refuses plain pip installs
        sh(f"{sys.executable} -m pip install -q --break-system-packages uv")
if not os.path.exists(".venv/bin/python"):  # safe to run this cell twice
    sh("uv venv -q --python 3.13.5 .venv")
sh("uv pip install -q --python .venv/bin/python -r requirements.txt")
print("setup done")
'''),
        code('''
# 3. Run the probe (about 20 minutes). Progress lines appear as it goes.
import subprocess
os.chdir("/content/mclp")
env = dict(os.environ, MCLP_BACKEND="process", PYTHONUNBUFFERED="1")
p = subprocess.Popen([".venv/bin/python", "-m", "harness.probe"], env=env,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
for line in p.stdout:
    print(line, end="", flush=True)
print("probe exit code:", p.wait())
'''),
        code('''
# 4. Download the results.
RESULT = "/content/mclp/data/probe.tar.gz"
if not os.path.exists(RESULT):
    print("no results file: copy the output of the cell above instead")
else:
    try:
        from google.colab import files
        files.download(RESULT)
    except ImportError:
        print("not on Colab: the results are at", RESULT)
'''),
    ]
    nb = {"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "name": "python3"},
                                       "language_info": {"name": "python"},
                                       "colab": {"provenance": []}},
          "nbformat": 4, "nbformat_minor": 5}
    OUT.write_text(json.dumps(nb, indent=1))
    print(f"{OUT} written: {OUT.stat().st_size / 1e3:.0f} kB, code fingerprint {digest[:16]}")


if __name__ == "__main__":
    main()

"""Build colab/cli/: the probe of colab/probe.ipynb as scripts for Google's Colab
CLI (PyPI google-colab-cli), so it can be run from a terminal with no browser tab.

Usage: python3 colab/make_cli.py
Then, with SESSION a name of your choice (run `colab new` once, never in a retry loop):

    COLAB_CLI_ASSIGN_RETRIES=0 colab new -s SESSION
    colab exec -s SESSION -f colab/cli/s1_unpack.py
    colab exec -s SESSION --timeout 900 -f colab/cli/s2_setup.py
    colab exec -s SESSION -f colab/cli/s3_start.py
    caffeinate -i colab exec -s SESSION --timeout 120 -f colab/cli/s4_watch.py
    colab download -s SESSION /content/mclp/data/probe.tar.gz probe.tar.gz
    colab stop -s SESSION

The code sent is the same archive the notebook carries (same fingerprint). The
probe runs as its own detached process and logs to a file, so a dropped
connection does not stop it; s4 only shows the log and keeps the session in use.
s4 can be run again after a drop. The scripts are generated and git-ignored.
"""
import base64
import hashlib

import make_notebook as nb

OUT = nb.REPO / "colab" / "cli"

SETUP = '''
# 2. Install etcd, build the delay proxy and create the pinned Python environment.
import os, shutil, subprocess, sys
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
if not os.path.exists(".venv/bin/python"):  # safe to run twice
    sh("uv venv -q --python 3.13.5 .venv")
sh("uv pip install -q --python .venv/bin/python -r requirements.txt")
print("setup done")
'''

START = '''
# 3. Start the probe as a detached process that logs to a file.
import os, subprocess
ROOT = "/content/mclp"
PID, LOG, EXIT = ROOT + "/probe.pid", ROOT + "/probe.log", ROOT + "/probe.exit"
def alive():
    try:
        os.kill(int(open(PID).read()), 0)
        return True
    except (OSError, ValueError):
        return False
if alive():
    print("probe already running, pid", open(PID).read().strip())
elif os.path.exists(EXIT):
    print("probe already finished, exit code", open(EXIT).read().strip())
else:
    env = dict(os.environ, MCLP_BACKEND="process", PYTHONUNBUFFERED="1")
    cmd = ".venv/bin/python -m harness.probe; echo $? > probe.exit.tmp; mv probe.exit.tmp probe.exit"
    p = subprocess.Popen(["bash", "-c", cmd], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                         stdout=open(LOG, "ab"), stderr=subprocess.STDOUT, start_new_session=True)
    open(PID, "w").write(str(p.pid))
    print("probe started, pid", p.pid)
'''

WATCH = '''
# 4. Show the probe's log until it finishes. Prints at least one line every 20 s.
import os, time
ROOT = "/content/mclp"
LOG, EXIT = ROOT + "/probe.log", ROOT + "/probe.exit"
pos, last, started = 0, time.time(), time.time()
while True:
    done = os.path.exists(EXIT)
    chunk = b""
    if os.path.exists(LOG):
        with open(LOG, "rb") as f:
            f.seek(pos)
            chunk = f.read()
            pos = f.tell()
    if chunk:
        print(chunk.decode(errors="replace"), end="", flush=True)
        last = time.time()
    elif done:
        break
    elif time.time() - last >= 20:
        print(f"[watch] waiting, {time.time() - started:.0f} s", flush=True)
        last = time.time()
    time.sleep(2)
print("probe exit code:", open(EXIT).read().strip())
print("results file present:", os.path.exists(ROOT + "/data/probe.tar.gz"))
'''


def main() -> None:
    data = nb.archive()
    digest = hashlib.sha256(data).hexdigest()
    b64 = base64.b64encode(data).decode()
    wrapped = "\n".join(b64[i:i + 100] for i in range(0, len(b64), 100))
    unpack = f'''
# 1. Unpack the harness code carried in this script.
import base64, hashlib, io, os, tarfile
ARCHIVE = """
{wrapped}
"""
raw = base64.b64decode(ARCHIVE)
assert hashlib.sha256(raw).hexdigest() == "{digest}", "the archive in this script is damaged"
os.makedirs("/content/mclp", exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(raw)) as t:
    t.extractall("/content/mclp")
print("code unpacked, fingerprint {digest[:16]}")
'''
    OUT.mkdir(exist_ok=True)
    for name, src in (("s1_unpack.py", unpack), ("s2_setup.py", SETUP), ("s3_start.py", START), ("s4_watch.py", WATCH)):
        (OUT / name).write_text(src.strip("\n") + "\n")
        compile(src, name, "exec")
    print(f"{OUT} written, code fingerprint {digest[:16]}")


if __name__ == "__main__":
    main()

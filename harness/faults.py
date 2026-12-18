"""The two fault mechanisms: network delay and a CPU limit.

Process backend: the delay is set on the delay proxy (procctl.py, proxy/delayproxy.go),
with the same meaning: severity is the one-way delay in whole milliseconds, applied
to all of the member's traffic in each direction. There is no CPU-limit fault there.
The rest of this text describes the Docker backend.

Network delay (D6: all of the member's traffic, both directions).
netem shapes outgoing traffic only, and this Docker Desktop kernel (6.12.76)
has no IFB device, so delay is set on both ends of the member's veth pair:
  - eth0 inside the member's namespace delays what the member sends;
  - the host-side veth in the Docker VM's namespace delays what it receives.
Severity is the one-way delay in whole milliseconds, applied on each side, so a
round trip through the member grows by 2 x severity. Steps only go up during a
run: lowering a netem delay mid-run reorders packets.

CPU limit. 'docker update --cpus' changes cpu.max on a running container; if
the cgroup update fails, docker exits non-zero. The stored value is read back
after every change, and the throttling it causes shows in the collector's CPU
columns.
"""
import re

from . import procctl
from .config import BACKEND, TC_HOST, cname, tc_helper
from .dockerctl import docker

# netem's queue limit, in packets (default 1000). Raised so the queue never
# overflows at the planned rates; overflow drops are read back and logged.
NETEM_LIMIT = 10000

_DELAY = re.compile(r"delay (\S+)")
_DROPPED = re.compile(r"dropped (\d+)")


def host_veth(member: str) -> str:
    """Name of the host-side veth for a member's eth0 (matched by ifindex)."""
    if BACKEND == "process":
        return None  # no network devices: the proxy is addressed by member name
    idx = docker("exec", tc_helper(member), "cat", "/sys/class/net/eth0/iflink").stdout.strip()
    for line in docker("exec", TC_HOST, "ip", "-o", "link").stdout.splitlines():
        num, _, rest = line.partition(": ")
        if num.strip() == idx:
            return rest.split(":")[0].split("@")[0]
    raise RuntimeError(f"no host-side veth found for {member} (iflink {idx})")


def _readback(text: str) -> dict:
    d, dr = _DELAY.search(text), _DROPPED.search(text)
    return {"delay": d.group(1) if d else None,
            "dropped": int(dr.group(1)) if dr else None,
            "raw": " ".join(text.split())[:300]}


def _netem(container: str, dev: str, ms: int) -> dict:
    out = docker("exec", container, "sh", "-c",
                 f"tc qdisc replace dev {dev} root netem delay {ms}ms limit {NETEM_LIMIT}"
                 f" && tc -s qdisc show dev {dev}").stdout
    return _readback(out)


def set_delay(member: str, veth: str, ms: int, sides: tuple = ("member", "host")) -> dict:
    if BACKEND == "process":
        return procctl.set_delay(member, ms)
    out = {}
    if "member" in sides:
        out["member_side"] = _netem(tc_helper(member), "eth0", ms)
    if "host" in sides:
        out["host_side"] = _netem(TC_HOST, veth, ms)
    return out


def show(member: str, veth: str) -> dict:
    if BACKEND == "process":
        return procctl.show(member)
    return {"member_side": _readback(docker("exec", tc_helper(member), "tc", "-s", "qdisc", "show",
                                            "dev", "eth0").stdout),
            "host_side": _readback(docker("exec", TC_HOST, "tc", "-s", "qdisc", "show",
                                          "dev", veth).stdout)}


def clear_delay(member: str, veth: str) -> dict:
    """Remove both netem qdiscs (an error on a clean interface is tolerated),
    then read back what is left."""
    if BACKEND == "process":
        return procctl.set_delay(member, 0)
    out = {}
    for side, container, dev in (("member_side", tc_helper(member), "eth0"),
                                 ("host_side", TC_HOST, veth)):
        docker("exec", container, "tc", "qdisc", "del", "dev", dev, "root", check=False)
        out[side] = " ".join(docker("exec", container, "tc", "qdisc", "show", "dev", dev).stdout.split())
    return out


def set_cpus(member: str, cpus: float) -> dict:
    """Change a running member's CPU limit and read it back."""
    if BACKEND == "process":
        raise RuntimeError("the CPU-limit fault needs the Docker backend")
    docker("update", "--cpus", f"{cpus:.2f}", cname(member))
    nano = int(docker("inspect", "-f", "{{.HostConfig.NanoCpus}}", cname(member)).stdout.strip())
    return {"set_cpus": round(cpus, 2), "readback_nanocpus": nano}

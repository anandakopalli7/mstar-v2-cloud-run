"""Run of the published reproduction materials, version v2.0, on a fresh machine.

It fetches the two published Zenodo records (exp.json names them), checks every file by size and hash,
extracts the archives into one new folder, makes the Python environment as the record's ENV.md says,
runs the commands of the record's START-HERE.md, section 6, and writes what happened to the folder ev/.

A pass shows that this machine, with these files, printed the lines that START-HERE.md asks for.
It is not an independent validation and not a test of the method.

Only Python's own modules are used here.
Usage:  python -B rep.py plan PLAN  [--root DIR] [--ev DIR] [--base EXE] [--python EXE] [--budget-min N]     (PLAN: a name in exp.json)
        python -B rep.py machine     prints the processor of this machine and whether it has AVX-512F
  --base EXE     make the environment from this Python 3.10 and not from the one this program runs under
  --python EXE   use this interpreter for the package's commands and install nothing (a dry run of this program)
"""
import argparse, csv, hashlib, json, os, platform, re, shutil, signal, subprocess, sys, threading, time, urllib.parse, urllib.request, zipfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
EXP = json.load(open(os.path.join(HERE, "exp.json"), encoding="utf-8"))
UA = {"User-Agent": "repro-run/1.0 (python-urllib)"}
API = "https://zenodo.org/api/records/%s"
GH = ("GITHUB_REPOSITORY GITHUB_SHA GITHUB_REF GITHUB_RUN_ID GITHUB_RUN_NUMBER GITHUB_RUN_ATTEMPT GITHUB_WORKFLOW GITHUB_WORKFLOW_REF "
      "GITHUB_EVENT_NAME GITHUB_SERVER_URL RUNNER_OS RUNNER_ARCH RUNNER_ENVIRONMENT ImageOS ImageVersion").split()
T0 = time.time()
EV = {"program": "rep.py", "started": None, "steps": [], "commands": []}


def now(): return time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())


def say(*a): print(*a, flush=True)


def save():
    json.dump(EV, open(os.path.join(EVD, "summary.json"), "w", encoding="utf-8", newline="\n"), indent=1, ensure_ascii=False)


def step(name, ok, **more):
    """One line of the record for a step that is not a command of the package."""
    e = dict(step=name, ok=bool(ok), **more); EV["steps"].append(e); save()
    say("%-6s %s" % ("ok" if ok else "FAILED", name) + ("" if ok else "  " + json.dumps(more, ensure_ascii=False)[:600]))
    return bool(ok)


def sha(path, alg="sha256"):
    h = hashlib.new(alg)
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""): h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------- the machine

def sysinfo(quiet=False):
    i = {"when": now(), "platform": platform.platform(), "system": platform.system(), "machine": platform.machine(),
         "logical_cpus": os.cpu_count(), "python_of_this_program": sys.version.split()[0]}
    try:
        if os.name == "nt":
            import ctypes, winreg
            i["avx512f"] = bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(41))          # PF_AVX512F_INSTRUCTIONS_AVAILABLE

            class M(ctypes.Structure):
                _fields_ = [("n", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(k, ctypes.c_ulonglong) for k in "abcdefg"]
            m = M(); m.n = ctypes.sizeof(M); ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)); i["memory_bytes"] = m.a
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                i["processor"] = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        else:
            for line in open("/proc/meminfo"):
                if line.startswith("MemTotal"): i["memory_bytes"] = int(line.split()[1]) * 1024
            for line in open("/proc/cpuinfo"):
                if line.startswith("model name"): i["processor"] = line.split(":", 1)[1].strip(); break
            i["avx512f"] = any(line.startswith("flags") and " avx512f" in line for line in open("/proc/cpuinfo"))
    except Exception as e: i["note"] = "processor or memory not read: %r" % (e,)
    if quiet: return i
    i["disk_free_bytes_at_start"] = shutil.disk_usage(ROOT).free
    i["github"] = {k: os.environ[k] for k in GH if k in os.environ}
    g = i["github"]
    if "GITHUB_RUN_ID" in g: i["run_url"] = "%s/%s/actions/runs/%s" % (g.get("GITHUB_SERVER_URL", ""), g.get("GITHUB_REPOSITORY", ""), g["GITHUB_RUN_ID"])
    EV["machine"] = i; save()
    say("machine:", i.get("platform"), "|", i.get("processor"), "| AVX-512F:", i.get("avx512f"), "|", i.get("logical_cpus"), "logical processors |", round(i.get("memory_bytes", 0) / 2**30, 1), "GB")


# ---------------------------------------------------------------- fetching

def ask(url, read, accept=None, tries=6):
    """One request for a description or an address, tried again when the server does not answer properly (as a download is)."""
    err = None
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=dict(UA, Accept=accept) if accept else UA), timeout=120) as r: return read(r)
        except Exception as e:
            err = repr(e); say("   no proper answer from %s (%s), try %d of %d" % (url, err[:200], k + 1, tries)); time.sleep(20 * (k + 1))
    raise RuntimeError("no proper answer from %s: %s" % (url, err))


def get_json(url): return ask(url, json.load, "application/json")


def download(url, dest, tries=4):
    err = None
    for k in range(tries):
        try:
            h1, h2, n = hashlib.sha256(), hashlib.md5(), 0
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=300) as r, open(dest, "wb") as f:
                for b in iter(lambda: r.read(1 << 20), b""): f.write(b); h1.update(b); h2.update(b); n += len(b)
            return {"bytes": n, "sha256": h1.hexdigest(), "md5": h2.hexdigest(), "tries": k + 1, "fetched": True}
        except Exception as e:
            err = repr(e); say("   fetch failed (%s), try %d of %d" % (err[:200], k + 1, tries)); time.sleep(15 * (k + 1))
    raise RuntimeError("could not fetch %s: %s" % (url, err))


def record(which):
    """The public record as Zenodo's interface describes it: DOI, version, and its files with size and MD5."""
    x = EXP[which]; j = get_json(API % x["record"]); files = j.get("files") or []
    if isinstance(files, dict): files = list((files.get("entries") or {}).values())
    F = {}
    for f in files:
        key = f.get("key") or f.get("filename")
        F[key] = {"bytes": f.get("size"), "md5": str(f.get("checksum") or "").replace("md5:", ""),
                  "url": (API % x["record"]) + "/files/" + urllib.parse.quote(key) + "/content"}
    doi = j.get("doi") or ((j.get("pids") or {}).get("doi") or {}).get("identifier")
    landed = ask("https://doi.org/" + x["doi"], lambda r: r.geturl().split("?")[0])
    meta = j.get("metadata") or {}
    return {"record_url": "https://zenodo.org/records/" + x["record"], "doi": doi, "doi_expected": x["doi"], "doi_leads_to": landed,
            "version": meta.get("version"), "publication_date": meta.get("publication_date"), "title": meta.get("title"),
            "state": j.get("status") or ("published" if j.get("is_published", True) else "draft"), "files": F}


def take(url, dest, known):
    """Fetch one file, or, where a file of the right size is already there, hash that one and say so."""
    if os.path.isfile(dest) and os.path.getsize(dest) == known["bytes"]:
        return {"bytes": known["bytes"], "sha256": sha(dest), "md5": sha(dest, "md5"), "tries": 0, "fetched": False}
    return download(url, dest)


def fetch_v2():
    x = EXP["v2"]; rec = record("v2"); got = {}; t = time.time(); os.makedirs(DL, exist_ok=True)
    for name, f in sorted(rec["files"].items()):
        say("   fetching", name, f["bytes"], "bytes"); got[name] = take(f["url"], os.path.join(DL, name), f)
    L = {}
    if x["list"] in got:
        for line in open(os.path.join(DL, x["list"]), encoding="utf-8").read().splitlines():
            if line.strip() and not line.startswith("#"): h, n = line.split(None, 1); L[n.strip().lstrip("*")] = h
    bad = [n for n in got if got[n]["bytes"] != rec["files"][n]["bytes"] or got[n]["md5"] != rec["files"][n]["md5"]]
    notlist = [n for n in L if n not in got or got[n]["sha256"] != L[n]]
    checks = {"the record is the expected one (DOI %s)" % x["doi"]: rec["doi"] == x["doi"],
              "the DOI leads to the record": rec["doi_leads_to"].rstrip("/") == rec["record_url"],
              "version label %s" % x["version"]: rec["version"] == x["version"],
              "%d files in the record" % x["files"]: len(rec["files"]) == x["files"] and len(got) == x["files"],
              "%d bytes together" % x["bytes"]: sum(v["bytes"] for v in got.values()) == x["bytes"],
              "every file has the size and MD5 that Zenodo states": not bad,
              "the checksum list has the expected SHA-256": got.get(x["list"], {}).get("sha256") == x["list_sha256"],
              "the list names the 14 other files, and each has the SHA-256 of the list": len(L) == x["files"] - 1 and sorted(L) == sorted(n for n in got if n != x["list"]) and not notlist,
              "the three archives have the SHA-256 printed in START-HERE.md and in the record's description": all(got.get(a, {}).get("sha256") == h for a, h in x["archives"].items())}
    EV["v2"] = dict(rec, files={n: dict(rec["files"][n], **got[n]) for n in got}, seconds=round(time.time() - t), fetched=sum(v["fetched"] for v in got.values()),
                    already_there=sum(not v["fetched"] for v in got.values()), checks=checks)
    for k, v in checks.items(): step("v2.0: " + k, v)
    return all(checks.values())


def fetch_v1():
    x = EXP["v1"]; rec = record("v1"); t = time.time(); os.makedirs(os.path.join(DL, "v1"), exist_ok=True)
    name = sorted(rec["files"])[0] if rec["files"] else None; got = None
    if len(rec["files"]) == 1:
        say("   fetching release v1.0:", name, rec["files"][name]["bytes"], "bytes"); got = take(rec["files"][name]["url"], os.path.join(DL, "v1", "v1.zip"), rec["files"][name])
    checks = {"release v1.0: the record is the expected one (DOI %s)" % x["doi"]: rec["doi"] == x["doi"],
              "release v1.0: the DOI leads to the record": rec["doi_leads_to"].rstrip("/") == rec["record_url"],
              "release v1.0: one file": len(rec["files"]) == 1,
              "release v1.0: %d bytes, and the MD5 and SHA-256 that START-HERE.md names" % x["bytes"]: bool(got) and (got["bytes"], got["md5"], got["sha256"]) == (x["bytes"], x["md5"], x["sha256"]),
              "release v1.0: size and MD5 as Zenodo states them": bool(got) and (got["bytes"], got["md5"]) == (rec["files"][name]["bytes"], rec["files"][name]["md5"])}
    EV["v1"] = dict(rec, name_in_the_record=name, file=got, seconds=round(time.time() - t), checks=checks)
    for k, v in checks.items(): step(k, v)
    if not all(checks.values()): return False
    dest = os.path.join(R, *x["save_as"].split("/")); there = os.path.isdir(os.path.dirname(dest)); os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(os.path.join(DL, "v1", "v1.zip"), dest)
    return step("release v1.0 saved, unchanged and not extracted, as " + x["save_as"], sha(dest) == x["sha256"], folder_was_there=there)


# ---------------------------------------------------------------- the folder

def listed(archives): return {r["file"]: r for r in csv.DictReader(open(os.path.join(DL, "FILES.csv"), encoding="utf-8")) if r["archive"] in archives}


def tree():
    T = {}
    for dp, dn, fn in os.walk(R):
        for f in fn: T[os.path.relpath(os.path.join(dp, f), R).replace("\\", "/")] = os.path.join(dp, f)
    return T


def compare_tree(archives):
    F = listed(archives); T = tree(); bad = sorted(f for f in F if f not in T or sha(T[f]) != F[f]["sha256"]); other = {}
    for f in T:
        if f not in F and "__pycache__" not in f:
            k = "new/" if f.startswith("new/") else "/".join(f.split("/")[:2]) if "/" in f else f; other[k] = other.get(k, 0) + 1
    return {"files_listed": len(F), "equal": len(F) - len(bad), "changed_or_missing": bad[:20], "other_files_by_folder": other}


def unpack(archives):
    if os.path.exists(R): return step("the folder for the extraction is new", False, folder=R)
    os.makedirs(R); t = time.time()
    for a in archives:
        with zipfile.ZipFile(os.path.join(DL, a)) as z: z.extractall(R)
    v = compare_tree(archives); EV["extraction"] = dict(v, archives=archives, seconds=round(time.time() - t), longest_full_path=max(len(p) for p in tree().values()))
    want = EXP["v2"]["files_inside"] if len(archives) == 3 else v["files_listed"]
    ok = step("extracted %s into one new folder: %d files, each with the SHA-256 of FILES.csv, nothing else there" % (", ".join(archives), want),
              v["equal"] == want and not v["changed_or_missing"] and not v["other_files_by_folder"], found=v)
    g = open(os.path.join(DL, "START-HERE.md"), encoding="utf-8").read(); miss = []
    for n, c in EXP["commands"].items():
        miss += [(n, s) for s in c["need"] if s not in c.get("need_not_in_guide", []) and s not in g]
    return step("every line this run asks for stands in the fetched START-HERE.md (except those marked as taken from the recorded runs)", not miss, missing=miss) and ok


# ---------------------------------------------------------------- the environment

def call(argv, cwd, log, timeout=None, env=None):
    """Run one process, write everything it prints to the log and to this program's output, stop it at the time limit."""
    e = {k: v for k, v in (env or os.environ).items() if k not in ("PYTHONPATH", "AUD_ROOT", "AUD_LOG", "AUD_TASK")}; e["PYTHONUNBUFFERED"] = "1"
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    t = time.time(); late = []; buf = []
    p = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=e, **kw)

    def stop():
        late.append(1)
        if os.name == "nt": subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else: os.killpg(p.pid, signal.SIGKILL)
    w = threading.Timer(timeout, stop) if timeout else None
    if w: w.start()
    with open(log, "ab") as f:
        f.write(("$ " + " ".join([os.path.basename(argv[0])] + argv[1:]) + "\n").encode("utf-8"))
        for raw in p.stdout:
            f.write(raw); f.flush(); buf.append(raw)
            try: sys.stdout.buffer.write(raw); sys.stdout.flush()
            except Exception: pass
    code = p.wait()
    if w: w.cancel()
    return (None if late else code), b"".join(buf).decode("utf-8", "replace"), round(time.time() - t, 1)


CORE = r"""
import ctypes, glob, os
out = []
for name in ("numpy", "scipy"):
    mod = __import__(name); base = os.path.dirname(os.path.dirname(mod.__file__))
    for d in sorted(glob.glob(os.path.join(base, name + ".libs", "*openblas*"))):
        try: lib = ctypes.CDLL(d)
        except Exception: out.append(name + ": library not loaded"); continue
        got = None
        for sym in ("openblas_get_corename64_", "openblas_get_corename", "scipy_openblas_get_corename64_", "scipy_openblas_get_corename"):
            try: f = getattr(lib, sym); f.restype = ctypes.c_char_p; got = f().decode(); break
            except AttributeError: pass
        out.append("%s: %s" % (name, got or "name not found"))
print("; ".join(out) or "no such library found")
"""
SETTINGS = ("OPENBLAS_CORETYPE", "NPY_DISABLE_CPU_FEATURES")       # not part of the published procedure; recorded when a run has them


def routines():
    """Which processor routines the linear-algebra libraries of numpy and scipy chose on this machine (information only, nothing is compared with it)."""
    try: la = subprocess.run([PY, "-c", CORE], capture_output=True, text=True, timeout=300).stdout.strip() or "not read"
    except Exception as e: la = "not read: %r" % e
    EV["environment"]["linear_algebra_routines"] = la; EV["environment"]["settings_of_this_run"] = {k: os.environ[k] for k in SETTINGS if k in os.environ}
    say("linear-algebra routines chosen on this processor: %s; settings of this run: %s" % (la, EV["environment"]["settings_of_this_run"] or "none"))
    print("::notice title=Linear-algebra routines::%s%s" % (la, "".join(" | %s=%s" % kv for kv in EV["environment"]["settings_of_this_run"].items())), flush=True)


def environment(given, base=None):
    global PY
    log = os.path.join(EVD, "log", "env.txt")
    if given:
        PY = os.path.abspath(given); out = subprocess.run([PY, "-c", "import sys; print(sys.version.split()[0])"], capture_output=True, text=True).stdout.strip()
        EV["environment"] = {"how": "an interpreter that was already on this machine was given to the program; nothing was installed in this run", "python": out}
        routines()
        return step("interpreter given: Python " + out, out.startswith(EXP["python"] + "."))
    base = os.path.abspath(base) if base else sys.executable
    full = subprocess.run([base, "-c", "import sys; print(' '.join(sys.version.split()))"], capture_output=True, text=True).stdout.strip()
    if not full.startswith(EXP["python"] + "."): return step("the interpreter from which the environment is made is Python %s" % EXP["python"], False, found=full, interpreter=base)
    venv = os.path.join(ROOT, "venv"); PY = os.path.join(venv, "Scripts", "python.exe") if os.name == "nt" else os.path.join(venv, "bin", "python")
    lines = [[base, "-m", "venv", venv],
             [PY, "-m", "pip", "install", "--require-hashes", "--only-binary", ":all:", "-r", "lock_win.txt"] if os.name == "nt" else [PY, "-m", "pip", "install", "-r", "requirements.txt"]]
    codes = []
    for a in lines:
        c, txt, s = call(a, R, log, timeout=1500); codes.append(c)
        if c != 0: break
    fr = subprocess.run([PY, "-m", "pip", "freeze"], capture_output=True, text=True).stdout.split() if codes == [0, 0] else []
    pv = subprocess.run([PY, "-m", "pip", "--version"], capture_output=True, text=True).stdout.strip() if codes == [0, 0] else ""
    EV["environment"] = {"how": "ENV.md of the package: " + ("the Windows lines, with the files named by hash in lock_win.txt" if os.name == "nt" else "the line for another system (requirements.txt, without hashes), which ENV.md calls not tested"),
                         "place": "outside the package folder, as in the author's recorded runs (START-HERE.md, section 5, step 4)", "lines": [" ".join(a[1:]) for a in lines], "exit_codes": codes,
                         "python": full.split()[0], "python_build": full, "interpreter": base if base != sys.executable else "the one this program runs under",
                         "pip": pv.split(" from ")[0], "installed": fr}
    if codes == [0, 0]: routines()
    return step("environment made: Python %s, %s" % (full.split()[0], ", ".join(fr)), codes == [0, 0], exit_codes=codes)


# ---------------------------------------------------------------- the commands of the package

def numbers(txt):
    """The package's lines 'FILE  N numbers,  M identical, largest difference X', also where the package adds 'DIFFERENT: k, e.g. [...]'."""
    rows = re.findall(r"^(\S+)\s+(\d+) numbers,\s+(\d+) identical, largest difference (\S+)[ \t]*(DIFFERENT: \d+[^\r\n]*)?\r?$", txt, re.M)
    if not rows: return None
    d = [float(r[3]) for r in rows]; noted = {r[0]: r[4].strip()[:400] for r in rows if r[4]}
    return {"result_files_with_a_count": len(rows), "numbers": sum(int(r[1]) for r in rows), "identical": sum(int(r[2]) for r in rows),
            "not_identical": sum(int(r[1]) - int(r[2]) for r in rows), "largest_difference": max(d),
            "files_where_the_package_notes_a_difference": noted,
            "the_package_s_own_total": next((l.strip()[:400] for l in txt.splitlines() if l.startswith("results:")), None)}


def keep_steps(label):
    """After a failed command: the package's own step logs (new/log/*.txt), the last 100,000 bytes of each, at most 80 files."""
    src = os.path.join(R, "new", "log"); dst = os.path.join(EVD, "log", label + "_steps"); n = 0
    if not os.path.isdir(src): return 0
    for f in sorted(os.listdir(src))[:80]:
        q = os.path.join(src, f)
        if f.endswith(".txt") and os.path.isfile(q):
            os.makedirs(dst, exist_ok=True); open(os.path.join(dst, f), "wb").write(open(q, "rb").read()[-100000:]); n += 1
    return n


def command(name, label=None, timeout=900, refuse=False):
    c = EXP["commands"][name]; label = label or name; log = os.path.join(EVD, "log", label + ".txt")
    say("\n=== %s: python -B %s" % (label, " ".join(c["argv"])))
    code, txt, s = call([PY, "-B"] + c["argv"], R, log, timeout=timeout)
    lines = [l for l in txt.strip().splitlines() if l.strip()]
    e = {"name": label, "command": "python -B " + " ".join(c["argv"]), "kind": c["kind"], "source": c["source"], "exit": code, "stopped_at_the_time_limit": code is None,
         "seconds": s, "seconds_on_record": c["record_seconds"], "traceback": "Traceback (most recent call last)" in txt, "last_line": lines[-1][:300] if lines else "", "log": "log/" + label + ".txt"}
    if refuse:
        e["expected"] = "has to refuse to start: release v1.0 is not there"
        e["passed"] = code not in (0, None) and "EQUAL TO THE RECORD" not in txt and ("NOT STARTED" in txt or "STOPPED" in txt)
    else:
        e["lines_asked_for"] = {s_: s_ in txt for s_ in c["need"]}; e["passed"] = code == 0 and all(e["lines_asked_for"].values())
        n = numbers(txt)
        if n: e["numbers_compared"] = n
        m = re.search(r"refused outside the package: (\d+)", txt)
        if m: e["refused_outside_the_folder"] = int(m.group(1))
        e["inputs"] = [l.strip()[:200] for l in txt.splitlines() if l.strip().startswith("inputs of")]
    if not e["passed"] and not refuse: e["step_logs_kept"] = keep_steps(label)
    EV["commands"].append(e); save(); say("%-6s %s  (exit %s, %s s)" % ("ok" if e["passed"] else "FAILED", label, code, s))
    return e


def left(): return DEADLINE - time.time() - 180 if DEADLINE else None


def long_command(name):
    """A long command starts only when the job has time for it; otherwise it is recorded as not started."""
    c = EXP["commands"][name]; t = left(); done = [x for x in EV["commands"] if x.get("seconds_on_record") and x["seconds_on_record"] >= 300 and x["exit"] == 0]
    ratio = max(x["seconds"] / x["seconds_on_record"] for x in done) if done else None
    guess = c["record_seconds"] * ratio * 1.15 if ratio else None
    if t is not None and (t < 300 or (guess and guess > t)):
        e = {"name": name, "command": "python -B " + " ".join(c["argv"]), "kind": c["kind"], "source": c["source"], "exit": None, "not_started": True, "passed": False,
             "why": "the time left in this job was %d s" % t + ("; at this machine's speed so far the command needs about %d s" % guess if guess else ""), "seconds_on_record": c["record_seconds"]}
        EV["commands"].append(e); save(); say("NOT STARTED %s: %s" % (name, e["why"])); return e
    return command(name, timeout=t)


def run_plan(plan):
    P = EXP["plans"][plan]; A = P["archives"]; ok = True
    for s in P["steps"]:
        if s == "refuse":
            for n in EXP["refuse_without_v1"]: ok &= command(n, label="refuse_" + n, timeout=300, refuse=True)["passed"]
        elif s == "v1":
            if not fetch_v1(): return False
        elif s == "check_v1":
            e = command("check", label="check_with_v1"); want = P["inputs_all_here"]
            rows = [l for l in e.get("inputs", []) if want == "all" or any(l.startswith(w) for w in want)]
            e["inputs_all_here"] = bool(rows) and all(l.rstrip().endswith("all here") for l in rows); e["passed"] = e["passed"] and e["inputs_all_here"]; save()
            n1 = [r for r in csv.DictReader(open(os.path.join(R, "NOT_INCLUDED.tsv"), encoding="utf-8"), delimiter="\t") if r.get("class") == "v1.0"]
            took = sum(os.path.isfile(os.path.join(R, r["file"])) and sha(os.path.join(R, r["file"])) == r["sha256"] for r in n1)
            ok &= step("with release v1.0: the check passes, no input of this plan's commands is missing, and %d files were taken out of release v1.0, each with its listed hash" % EXP["v1"]["files_taken_out"],
                       e["passed"] and took == EXP["v1"]["files_taken_out"], taken_out=took, listed=len(n1), inputs=rows)
            if not ok: return False
        elif EXP["commands"][s]["record_seconds"] and EXP["commands"][s]["record_seconds"] >= 300: ok &= long_command(s)["passed"]
        else: ok &= command(s)["passed"]
    return ok


# ---------------------------------------------------------------- the record of the run

SECRET = re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY|AKIA[0-9A-Z]{16}|(?i:authorization:\s*\S+)|(?i:password\s*[=:]\s*\S+)")


def seal(plan, ok):
    A = EXP["plans"][plan]["archives"]
    if os.path.isdir(R) and os.path.isfile(os.path.join(DL, "FILES.csv")):
        v = compare_tree(A); size = sum(os.path.getsize(p) for p in tree().values())
        EV["folder_at_the_end"] = dict(v, bytes=size, note="for information: files of the archives that a command replaced are listed as changed")
    EV["ended"] = now(); EV["seconds"] = round(time.time() - T0); EV["passed"] = bool(ok); save()
    m = EV.get("machine", {}); L = ["# Run of the reproduction materials v2.0: plan `%s`" % plan, "",
        "**%s.** %s" % ("PASSED" if ok else "NOT PASSED: at least one step failed or was not started", EXP["plans"][plan]["what"][:1].upper() + EXP["plans"][plan]["what"][1:] + "."), ""] + (
        ["**Diagnostic run, not the published procedure: it was started with %s.** Its result says what that setting does on this processor and nothing more." % ", ".join("`%s=%s`" % kv for kv in EV["environment"]["settings_of_this_run"].items()), ""] if EV.get("environment", {}).get("settings_of_this_run") else []) + [
        "A pass shows that this machine, with the files fetched from the two published records, printed the lines that `START-HERE.md` asks for. "
        "The run was started by the author of the materials. It is not an independent validation and not a test of the method.", "",
        "- Records: https://doi.org/%s (version %s) and https://doi.org/%s (release v1.0)" % (EXP["v2"]["doi"], EXP["v2"]["version"], EXP["v1"]["doi"]),
        "- SHA-256 of the fetched checksum list: `%s`" % EV.get("v2", {}).get("files", {}).get(EXP["v2"]["list"], {}).get("sha256"),
        "- Machine: %s; %s (AVX-512F: %s); %s logical processors; %.1f GB memory" % (m.get("platform"), m.get("processor"), {True: "yes", False: "no"}.get(m.get("avx512f"), "not read"), m.get("logical_cpus"), m.get("memory_bytes", 0) / 2**30),
        "- Environment: %s" % json.dumps({k: v for k, v in EV.get("environment", {}).items() if k in ("how", "python", "python_build", "pip", "installed", "linear_algebra_routines", "settings_of_this_run")}, ensure_ascii=False),
        "- Started %s, ended %s (%d s)" % (EV["started"], EV["ended"], EV["seconds"])]
    if m.get("run_url"): L.append("- Run: %s (commit `%s`)" % (m["run_url"], m["github"].get("GITHUB_SHA")))
    L += ["", "## Steps", "", "| Result | Step |", "|---|---|"] + ["| %s | %s |" % ("ok" if s["ok"] else "**FAILED**", s["step"]) for s in EV["steps"]]
    L += ["", "## Commands of the package", "", "| Result | Command | Exit | Seconds here | Seconds on the author's computer | Lines asked for | Numbers compared |", "|---|---|---|---|---|---|---|"]
    for e in EV["commands"]:
        res = "not started" if e.get("not_started") else "ok" if e["passed"] else "**FAILED**"
        need = e.get("expected") or ("%d of %d printed" % (sum(e.get("lines_asked_for", {}).values()), len(e.get("lines_asked_for", {}))) if "lines_asked_for" in e else e.get("why", ""))
        n = e.get("numbers_compared"); num = "%d in %d files: %d identical, %d not identical, largest difference %g; files where the package notes a difference: %d" % (n["numbers"], n["result_files_with_a_count"], n["identical"], n["not_identical"], n["largest_difference"], len(n["files_where_the_package_notes_a_difference"])) if n else ""
        L.append("| %s | `%s` | %s | %s | %s | %s | %s |" % (res, e["command"], e.get("exit"), e.get("seconds", ""), e.get("seconds_on_record") or "", need, num))
    open(os.path.join(EVD, "SUMMARY.md"), "w", encoding="utf-8", newline="\n").write("\n".join(L) + "\n")
    hits = []; names = {k for k in os.environ if re.search(r"TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|API_?KEY", k, re.I)}; vals = {os.environ[k] for k in names if len(os.environ[k]) >= 8}
    files = sorted(os.path.join(dp, f) for dp, dn, fn in os.walk(EVD) for f in fn if f not in ("SHA256SUMS.txt", "SEAL_OK"))
    for p in files:
        t = open(p, encoding="utf-8", errors="replace").read()
        if SECRET.search(t) or any(v in t for v in vals): hits.append(os.path.relpath(p, EVD).replace("\\", "/"))
    with open(os.path.join(EVD, "SHA256SUMS.txt"), "w", encoding="utf-8", newline="\n") as f:
        for p in files: f.write("%s  %s\n" % (sha(p), os.path.relpath(p, EVD).replace("\\", "/")))
    say("\nrecord of the run: %d files in %s; files with something that looks like a credential: %s" % (len(files) + 1, EVD, hits or "none"))
    if not hits: open(os.path.join(EVD, "SEAL_OK"), "w").write("no credential found in the record of the run\n")
    return not hits


def main():
    global ROOT, DL, R, EVD, PY, DEADLINE
    if sys.argv[1:] == ["machine"]:                     # one line for the run's page, before anything is fetched
        i = sysinfo(quiet=True); print("::notice title=Machine::%s | AVX-512F: %s | %s logical processors | %s" % (i.get("processor"), i.get("avx512f"), i.get("logical_cpus"), i.get("platform"))); return
    ap = argparse.ArgumentParser(); ap.add_argument("word", choices=["plan"]); ap.add_argument("plan", choices=sorted(EXP["plans"]))
    ap.add_argument("--root"); ap.add_argument("--ev"); ap.add_argument("--base"); ap.add_argument("--python"); ap.add_argument("--budget-min", type=float)
    a = ap.parse_args()
    try: sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
    ROOT = os.path.abspath(a.root or os.path.join(os.environ.get("RUNNER_TEMP") or os.getcwd(), "w")); DL = os.path.join(ROOT, "dl"); R = os.path.join(ROOT, "r")
    EVD = os.path.abspath(a.ev or "ev"); PY = None; DEADLINE = T0 + a.budget_min * 60 if a.budget_min else None
    if os.path.isdir(EVD): shutil.rmtree(EVD)
    os.makedirs(os.path.join(EVD, "log")); os.makedirs(ROOT, exist_ok=True)
    EV.update(started=now(), plan=a.plan, what=EXP["plans"][a.plan]["what"], time_limit_minutes=a.budget_min)
    ok = False
    try:
        sysinfo()
        ok = fetch_v2() and unpack(EXP["plans"][a.plan]["archives"]) and environment(a.python, a.base) and run_plan(a.plan)
    except Exception as e:
        import traceback
        step("the program itself ran to its end", False, error=repr(e), where=traceback.format_exc()[-1500:])
    sealed = seal(a.plan, ok)
    say("\n%s: plan %s" % ("RUN PASSED" if ok and sealed else "RUN NOT PASSED", a.plan)); sys.exit(0 if ok and sealed else 1)


if __name__ == "__main__": main()

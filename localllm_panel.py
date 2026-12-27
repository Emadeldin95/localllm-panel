#!/usr/bin/env python
"""LocalLLM Panel - a local web control panel for Ollama.

Standard library only. Binds 127.0.0.1. See README.md.

    python localllm_panel.py [--port 8788] [--ollama http://127.0.0.1:11434] [--no-browser]
                           [--models-dir DIR] [--data-dir DIR]
"""
import argparse
import collections
import datetime
import html as htmllib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
STATIC_DIR = os.path.join(HERE, "static")
VERSION = "0.2.1"
USER_AGENT = "localllm-panel/" + VERSION
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
MARKET_TTL = 30 * 60
KV_GIB = 1.5  # extra memory assumed for ~8k context (KV cache + buffers), in GiB

CFG = {"ollama": DEFAULT_OLLAMA_URL, "port": 8788, "models_dir": None}

# Ollama is local: never go through a system proxy for it.
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class OllamaDown(Exception):
    pass


class PanelError(Exception):
    def __init__(self, msg, status=400):
        Exception.__init__(self, msg)
        self.status = status


# --------------------------------------------------------------------------
# small persistence helpers
# --------------------------------------------------------------------------
_file_lock = threading.RLock()


def _path(name):
    return os.path.join(DATA_DIR, name)


def load_json(name, default):
    try:
        with _file_lock, open(_path(name), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(name, obj):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = _path(name + ".tmp")
    with _file_lock:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2)
        os.replace(tmp, _path(name))


DEFAULT_SETTINGS = {"keep_alive": "5m"}


def get_settings():
    s = dict(DEFAULT_SETTINGS)
    s.update(load_json("settings.json", {}) or {})
    return s


def get_schedules():
    schedules = load_json("schedules.json", [])
    return schedules if isinstance(schedules, list) else []


# --------------------------------------------------------------------------
# activity log
# --------------------------------------------------------------------------
ACTIVITY = collections.deque(maxlen=100)
_act_lock = threading.Lock()


def log_activity(action, model, result):
    rec = {
        "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "action": action,
        "model": model or "",
        "result": str(result)[:300],
    }
    with _act_lock:
        ACTIVITY.append(rec)
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(_path("activity.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            pass


def load_activity():
    try:
        with open(_path("activity.jsonl"), "r", encoding="utf-8") as f:
            lines = f.readlines()[-100:]
        for ln in lines:
            try:
                ACTIVITY.append(json.loads(ln))
            except ValueError:
                pass
    except OSError:
        pass


# --------------------------------------------------------------------------
# Ollama client
# --------------------------------------------------------------------------
def _parse(raw):
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return {"raw": raw.decode("utf-8", "replace")[:500]}


def oll(method, path, body=None, timeout=30, *, endpoint=None):
    """Call Ollama. Returns (status, obj). Raises OllamaDown if unreachable."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request((endpoint or CFG["ollama"]) + path, data=data, method=method, headers=headers)
    try:
        with _LOCAL_OPENER.open(req, timeout=timeout) as r:
            return r.status, _parse(r.read())
    except urllib.error.HTTPError as e:
        return e.code, _parse(e.read())
    except (urllib.error.URLError, OSError) as e:
        raise OllamaDown(str(e))


def oll_ok(method, path, body=None, timeout=30):
    st, obj = oll(method, path, body, timeout)
    if st >= 400:
        msg = obj.get("error") if isinstance(obj, dict) else None
        if st == 404 and not msg:
            msg = "endpoint not found (old Ollama server?)"
        raise PanelError("Ollama %s: %s" % (st, msg or obj), 502 if st >= 500 else st)
    return obj


def oll_stream(path, body, timeout=300):
    """Open a streaming POST; returns the response object (iterate lines)."""
    req = urllib.request.Request(
        CFG["ollama"] + path,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        return _LOCAL_OPENER.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        obj = _parse(e.read())
        raise PanelError("Ollama %s: %s" % (e.code, obj.get("error", obj) if isinstance(obj, dict) else obj), e.code)
    except (urllib.error.URLError, OSError) as e:
        raise OllamaDown(str(e))


def models_dir():
    if CFG.get("models_dir"):
        return CFG["models_dir"]
    env = os.environ.get("OLLAMA_MODELS")
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".ollama", "models")


# --------------------------------------------------------------------------
# GPU / disk
# --------------------------------------------------------------------------
_gpu_cache = {"t": 0, "v": None}


def gpu_info():
    now = time.time()
    if _gpu_cache["v"] is not None and now - _gpu_cache["t"] < 2:
        return _gpu_cache["v"]
    out = {"available": False, "gpus": [], "error": None}
    exe = shutil.which("nvidia-smi")
    if not exe:
        out["error"] = "nvidia-smi not found"
    else:
        try:
            r = subprocess.run(
                [exe, "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=6)
            if r.returncode != 0:
                out["error"] = (r.stderr or r.stdout or "nvidia-smi failed").strip()[:200]
            else:
                for ln in r.stdout.strip().splitlines():
                    p = [x.strip() for x in ln.split(",")]
                    if len(p) < 5:
                        continue

                    def num(x):
                        try:
                            return float(x)
                        except ValueError:
                            return None
                    out["gpus"].append({
                        "name": p[0], "mem_used_mib": num(p[1]), "mem_total_mib": num(p[2]),
                        "util_pct": num(p[3]), "temp_c": num(p[4])})
                out["available"] = bool(out["gpus"])
        except (OSError, subprocess.SubprocessError) as e:
            out["error"] = str(e)[:200]
    _gpu_cache["t"] = now
    _gpu_cache["v"] = out
    return out


def vram_total_bytes():
    g = gpu_info()
    if g["available"]:
        tot = max((x["mem_total_mib"] or 0) for x in g["gpus"])
        if tot:
            return tot * 1024 * 1024
    return None


def fits_gpu(size_bytes):
    """Estimate: weights + ~1.5 GiB (8k ctx) against total VRAM."""
    vram = vram_total_bytes()
    if not size_bytes or not vram:
        return {"level": "unknown", "need_gib": None}
    need = size_bytes + KV_GIB * 1024 ** 3
    ratio = need / float(vram)
    level = "fits" if ratio <= 0.9 else ("tight" if ratio <= 1.0 else "spills")
    return {"level": level, "need_gib": round(need / 1024 ** 3, 1),
            "vram_gib": round(vram / 1024 ** 3, 1)}


def disk_info(models_total):
    d = models_dir()
    probe = d
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    info = {"models_dir": d, "models_bytes": models_total, "free_bytes": None, "total_bytes": None}
    try:
        u = shutil.disk_usage(probe or ".")
        info["free_bytes"] = u.free
        info["total_bytes"] = u.total
    except OSError as e:
        info["error"] = str(e)
    return info


# --------------------------------------------------------------------------
# marketplace (ollama.com scraping) - defensive, cached
# --------------------------------------------------------------------------
_market_cache = collections.OrderedDict()
_market_lock = threading.Lock()


def fetch_page(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def cached(key, fn, refresh=False):
    """Cache successful responses; retry failures on the next request."""
    with _market_lock:
        hit = _market_cache.get(key)
        if hit and not refresh and time.time() - hit[0] < MARKET_TTL:
            _market_cache.move_to_end(key)
            return dict(hit[1], cached=True, stale=False)
    val = fn()
    if val.get("ok"):
        with _market_lock:
            _market_cache[key] = (time.time(), val)
            _market_cache.move_to_end(key)
            if len(_market_cache) > 256:
                _market_cache.popitem(last=False)
        return dict(val, cached=False, stale=False)
    # A concurrent refresh may have supplied a newer successful response.
    with _market_lock:
        hit = _market_cache.get(key)
    if hit:
        return dict(hit[1], cached=True, stale=True,
                    message=val.get("message", "Could not refresh ollama.com."),
                    retry_after=0)
    return dict(val, cached=False, stale=False, retry_after=0)


def _txt(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = htmllib.unescape(s).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def parse_search(page):
    results = []
    # Current layout: <li> blocks holding <a href="/library/NAME"> with an h2 title.
    for m in re.finditer(r"<li\b[^>]*>(.*?)</li>", page, re.S):
        blk = m.group(1)
        h = re.search(r'''<a\b[^>]*\bhref=["']/((?:library/)?[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?)["']''', blk, re.I)
        if not h or "<h2" not in blk and "x-test-search-response-title" not in blk:
            continue
        path = h.group(1)
        name = path[len("library/"):] if path.startswith("library/") else path
        desc = re.search(r"<p[^>]*(?:line-clamp|max-w-lg|text-neutral-800)[^>]*>(.*?)</p>", blk, re.S)
        caps = [_txt(x) for x in re.findall(
            r'class="[^"]*(?:bg-indigo-50|x-test-capability)[^"]*"[^>]*>(.*?)</span>', blk, re.S)]
        caps += [_txt(x) for x in re.findall(r'x-test-capability[^>]*>(.*?)</span>', blk, re.S)]
        sizes = [_txt(x) for x in re.findall(
            r'class="[^"]*(?:bg-\[#ddf4ff\]|x-test-size)[^"]*"[^>]*>(.*?)</span>', blk, re.S)]
        sizes += [_txt(x) for x in re.findall(r'x-test-size[^>]*>(.*?)</span>', blk, re.S)]
        pulls = re.search(r'title="([\d,]+) downloads"', blk)
        pulls_short = None
        if pulls:
            pulls_short = None
            pm = re.search(r'title="[\d,]+ downloads".*?<span\s*>([^<]+)</span>', blk, re.S)
            pulls_short = _txt(pm.group(1)) if pm else pulls.group(1)
        else:
            pm = re.search(r"x-test-pull-count[^>]*>(.*?)</span>", blk, re.S)
            pulls_short = _txt(pm.group(1)) if pm else None
        if not pulls_short:  # library page layout: <span >121.9M</span> ... Pulls
            pm = re.search(r"<span\s*>\s*([\d.,]+\s*[KMB]?)\s*</span>\s*<span[^>]*>(?:&nbsp;|\s)*Pulls", blk, re.S)
            pulls_short = _txt(pm.group(1)) if pm else None
        upd = re.search(r'title="(Updated [^"]+)"', blk)
        upd_txt = upd.group(1) if upd else None
        if not upd_txt:
            um = re.search(r"x-test-updated[^>]*>(.*?)</span>", blk, re.S)
            upd_txt = _txt(um.group(1)) if um else None
        if not upd_txt:  # library page layout: Updated&nbsp;</span><span >2 years ago</span>
            um = re.search(r"Updated(?:&nbsp;|\s)*</span>\s*<span[^>]*>([^<]+)</span>", blk, re.S)
            upd_txt = "Updated " + _txt(um.group(1)) if um else None
        tagcount = re.search(r"(\d+)\s+tags?\b", _txt(blk), re.I)
        seen = set()
        caps = [c for c in caps if c and not (c in seen or seen.add(c))]
        sizes = [c for c in sizes if c]
        results.append({
            "name": name,
            "description": _txt(desc.group(1)) if desc else "",
            "capabilities": caps,
            "pulls": pulls_short,
            "sizes": sizes,
            "tag_count": int(tagcount.group(1)) if tagcount else None,
            "updated": upd_txt,
        })
    return results


def search_market(q):
    q = (q or "").strip()
    url = "https://ollama.com/search?q=" + urllib.parse.quote(q)

    def go():
        try:
            page = fetch_page(url)
        except (urllib.error.URLError, OSError) as e:
            return {"ok": False, "url": url, "message": "Could not fetch ollama.com: %s" % e, "results": []}
        res = parse_search(page)
        if res:
            return {"ok": True, "url": url, "results": res}
        if re.search(r'data-result-count="0"', page) or "No models found" in page:
            return {"ok": True, "url": url, "results": [], "message": "No models matched."}
        return {"ok": False, "url": url, "results": [],
                "message": "Could not parse the ollama.com search page (its layout may have changed). "
                           "Open it in the browser instead."}
    return cached("search:" + q.lower(), go)


def market_library(sort, refresh=False):
    """Full ollama.com library list (one page, ~280 models), sort = popular | newest."""
    if sort not in ("popular", "newest"):
        raise ValueError("sort must be popular or newest")
    url = "https://ollama.com/library?sort=" + sort

    def go():
        try:
            page = fetch_page(url)
        except (urllib.error.URLError, OSError) as e:
            return {"ok": False, "url": url, "message": "Could not fetch ollama.com: %s" % e, "results": []}
        res = parse_search(page)
        if res:
            return {"ok": True, "url": url, "results": res}
        return {"ok": False, "url": url, "results": [],
                "message": "Could not parse the ollama.com search page (its layout may have changed). "
                           "Open it in the browser instead."}
    return cached("library:" + sort, go, refresh)


SIZE_AMOUNT = r"\d+(?:\.\d+)?\s*(?:[KMGT]B|B)"


def parse_size_bytes(txt):
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(GB|MB|TB|KB|B)\s*", txt or "", re.I)
    if not m:
        return None
    mult = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}[m.group(2).upper()]
    return int(float(m.group(1)) * mult)


def parse_tags(page, base):
    out = []
    seen = set()
    parts = re.split(r'<div class="group px-4 py-3">', page)[1:]
    for blk in parts:
        h = re.search(r'<a href="/(?:library/)?([^"]+)"\s+class="group-hover:underline"', blk)
        if not h:
            h = re.search(r'<span class="group-hover:underline">([^<]+)</span>', blk)
        if not h:
            continue
        name = htmllib.unescape(h.group(1)).strip()
        if name in seen:
            continue
        seen.add(name)
        desk = blk.split("hidden md:flex", 1)
        desk = desk[1] if len(desk) > 1 else blk
        size = re.search(r'<p\s+class="col-span-2[^"]*">\s*(' + SIZE_AMOUNT + r')'
                         r'(?:\s*[-–—]\s*(' + SIZE_AMOUNT + r'))?\s*</p>', desk, re.I)
        ctx = re.search(r'<p\s+class="col-span-2[^"]*">\s*([\d.]+\s*[KM]?)\s*</p>', desk)
        inp = re.search(r'<div class="col-span-2[^"]*">\s*([^<]*?)\s*(?:<|$)', desk)
        dig = re.search(r'<span class="font-mono text-\[11px\]">\s*([0-9a-f]{6,})\s*</span>', desk)
        upd = None
        if dig:
            tail = desk[dig.end():dig.end() + 200]
            tail = _txt(tail.split("<", 1)[0])
            upd = re.sub(r"^[^A-Za-z0-9]+", "", tail) or None
        tag = name.split(":", 1)[-1]
        sizes = [part.replace(" ", "") for part in size.groups() if part] if size else []
        out.append({
            "name": name if ":" in name else base + ":" + name,
            "tag": tag,
            "size": " – ".join(sizes) or None,
            "size_bytes": max(map(parse_size_bytes, sizes), default=None),
            "is_cloud": tag.lower() == "cloud" or tag.lower().endswith("-cloud"),
            "context": ctx.group(1).strip() if ctx else None,
            "input": inp.group(1).strip() if inp and inp.group(1).strip() else None,
            "digest": dig.group(1) if dig else None,
            "updated": upd,
        })
    return out


def market_tags(name):
    name = (name or "").strip().strip("/")
    if not re.match(r"^[A-Za-z0-9_.\-]+(/[A-Za-z0-9_.\-]+)?$", name):
        raise PanelError("bad model name")
    url = "https://ollama.com/%s/tags" % (name if "/" in name else "library/" + name)

    def go():
        try:
            page = fetch_page(url)
        except (urllib.error.URLError, OSError) as e:
            return {"ok": False, "url": url, "message": "Could not fetch ollama.com: %s" % e, "tags": []}
        tags = parse_tags(page, name)
        if tags:
            return {"ok": True, "url": url, "tags": tags}
        return {"ok": False, "url": url, "tags": [],
                "message": "Could not parse the tags page (its layout may have changed). "
                           "Open it in the browser instead."}
    res = cached("tags:" + name.lower(), go)
    res = dict(res)
    res["tags"] = [dict(t, fits=fits_gpu(t.get("size_bytes"))) for t in res.get("tags", [])]
    return res


# --------------------------------------------------------------------------
# models
# --------------------------------------------------------------------------
_ctx_cache = {}


def context_length_for(name, digest, details):
    key = (name, digest)
    if key in _ctx_cache:
        return _ctx_cache[key]
    cl = (details or {}).get("context_length")
    if not cl:
        try:
            st, obj = oll("POST", "/api/show", {"model": name}, timeout=15)
            if st == 200:
                for k, v in (obj.get("model_info") or {}).items():
                    if k.endswith(".context_length") and isinstance(v, int):
                        cl = v
                        break
        except OllamaDown:
            return None
    if cl:
        _ctx_cache[key] = cl
    return cl


def list_models():
    obj = oll_ok("GET", "/api/tags")
    presets = load_json("presets.json", {})
    out = []
    for m in obj.get("models", []):
        d = m.get("details") or {}
        name = m.get("name") or m.get("model")
        out.append({
            "name": name,
            "family": d.get("family"),
            "parameter_size": d.get("parameter_size"),
            "quantization": d.get("quantization_level"),
            "size": m.get("size", 0),
            "modified_at": m.get("modified_at"),
            "digest": (m.get("digest") or "")[:12],
            "context_length": context_length_for(name, m.get("digest"), d),
            "capabilities": m.get("capabilities"),
            "fits": fits_gpu(m.get("size")),
            "preset_of": (presets.get(name) or {}).get("base") if isinstance(presets, dict) else None,
        })
    return out


def show_model(name):
    return oll_ok("POST", "/api/show", {"model": name}, timeout=20)


# --------------------------------------------------------------------------
# downloads (pull queue)
# --------------------------------------------------------------------------
CANCEL_MSG = ("cancelled (the downloaded part stays under Leftovers, unless Ollama restarts "
              "without OLLAMA_NOPRUNE=1)")
# A failed pull is retried after these waits (seconds). A try that made progress resets the count,
# so a long download on a flaky line keeps going as long as it keeps moving.
RETRY_WAITS = (15, 30, 60, 120, 240)
# Ollama errors that a retry cannot fix (bad name, missing tag, no access).
FATAL_PULL_RE = re.compile(r"not found|does not exist|manifest unknown|unauthorized|invalid model name|"
                           r"no space left|disk full|permission denied|access is denied|forbidden", re.I)
ACTIVE_DOWNLOADS = ("queued", "running")


def pull_key(model):
    name, _, tag = model.lower().partition(":")
    return name + ":" + (tag or "latest")


def close_pull_stream(response):
    try:
        response.close()
    except (OSError, ValueError, http.client.HTTPException):
        pass


class Job:
    def __init__(self, jid, model):
        self.id = jid
        self.model = model
        self.status = "queued"  # queued running done error cancelled
        self.message = "queued"
        self.layers = {}
        self.samples = collections.deque(maxlen=40)
        self.cancel = False
        self.resp = None
        self.started = None
        self.finished = None
        self.retryable = False  # set by _run when the failure is worth another try
        self.failures = 0       # failed tries in a row without progress
        self.not_before = 0     # a queued retry waits until this time

    def progress(self):
        return sum(min(l["completed"], l["total"]) for l in self.layers.values())

    def to_dict(self):
        total = sum(l["total"] for l in self.layers.values())
        done = sum(min(l["completed"], l["total"]) for l in self.layers.values())
        speed = None
        if len(self.samples) >= 2 and self.status == "running":
            t0, c0 = self.samples[0]
            t1, c1 = self.samples[-1]
            if t1 - t0 > 0.5 and c1 >= c0:
                speed = (c1 - c0) / (t1 - t0)
        eta = None
        if speed and speed > 0 and total > done:
            eta = (total - done) / speed
        retry_in = None
        if self.status == "queued" and self.not_before:
            retry_in = max(0, self.not_before - time.time())
        return {"id": self.id, "model": self.model, "status": self.status, "message": self.message,
                "total": total, "completed": done, "layers": len(self.layers),
                "speed_bps": speed, "eta_s": eta, "started": self.started, "finished": self.finished,
                "retry_in_s": retry_in, "failures": self.failures,
                "cancel_requested": self.status == "running" and self.cancel}


# Keep Windows from going to sleep on idle while a download is queued or running.
# SetThreadExecutionState is per thread, so only the download worker thread calls it.
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def _set_keep_awake(on):
    if os.name != "nt":
        return False
    try:
        import ctypes
        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if on else 0)
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except Exception:
        return False


class Downloads:
    """One-at-a-time pull queue. Queued and running jobs are saved to data/downloads.json,
    so a panel that stops (window closed, crash, reboot) picks them up again on start."""

    def __init__(self, restore=True):
        self.jobs = []
        self.cv = threading.Condition()
        self.seq = 0
        self.awake = False
        if restore:
            self._restore()
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()

    # -- persistence -------------------------------------------------------
    def _save(self):
        """Caller holds self.cv."""
        keep = [{"model": j.model, "status": j.status, "failures": j.failures, "not_before": j.not_before}
                for j in self.jobs if j.status in ACTIVE_DOWNLOADS and not j.cancel]
        completed = [j.to_dict() for j in self.jobs if j.status not in ACTIVE_DOWNLOADS][-20:]
        try:
            save_json("downloads.json", {"jobs": keep, "history": completed})
        except OSError:
            pass

    def _restore(self):
        data = load_json("downloads.json", {})
        items = data.get("jobs") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return
        with self.cv:
            history = data.get("history")
            for it in history[-20:] if isinstance(history, list) else []:
                if not isinstance(it, dict) or it.get("status") not in ("done", "error", "cancelled"):
                    continue
                model = it.get("model")
                if not isinstance(model, str) or not NAME_RE.fullmatch(model):
                    continue
                self.seq += 1
                job = Job(self.seq, model)
                job.status = it["status"]
                job.message = str(it.get("message", ""))[:1000]
                job.finished = it.get("finished")
                total, done = it.get("total"), it.get("completed")
                if type(total) is int and type(done) is int and 0 <= done <= total:
                    job.layers["restored"] = {"total": total, "completed": done}
                self.jobs.append(job)
            for it in items:
                if not isinstance(it, dict):
                    continue
                model = it.get("model")
                if not (isinstance(model, str) and NAME_RE.match(model)):
                    continue
                if any(j.status in ACTIVE_DOWNLOADS and pull_key(j.model) == pull_key(model) for j in self.jobs):
                    continue
                self.seq += 1
                job = Job(self.seq, model)
                failures = it.get("failures")
                if type(failures) is int and 0 <= failures <= len(RETRY_WAITS):
                    job.failures = failures
                not_before = it.get("not_before")
                if job.failures and type(not_before) in (int, float) and 0 < not_before <= time.time() + RETRY_WAITS[-1]:
                    job.not_before = not_before
                if it.get("status") == "running":
                    job.message = "resuming (the panel stopped during this download)"
                    log_activity("pull", model, "interrupted: the panel stopped during the download; resuming")
                else:
                    job.message = "queued (restored after the panel restarted)"
                    log_activity("pull-queued", model, "job %d (restored after the panel restarted)" % job.id)
                self.jobs.append(job)
            self._save()

    # -- queue -------------------------------------------------------------
    def add(self, model):
        with self.cv:
            for j in self.jobs:
                if j.status in ACTIVE_DOWNLOADS and pull_key(j.model) == pull_key(model):
                    raise PanelError("%s is already queued or downloading" % model)
            self.seq += 1
            job = Job(self.seq, model)
            self.jobs.append(job)
            history = [j.id for j in self.jobs if j.status not in ACTIVE_DOWNLOADS]
            if len(history) > 20:
                expired = set(history[:-20])
                self.jobs = [j for j in self.jobs if j.id not in expired]
            self._save()
            self.cv.notify()
        return job

    def cancel(self, jid):
        with self.cv:
            for j in self.jobs:
                if j.id == jid and j.status in ACTIVE_DOWNLOADS and not j.cancel:
                    j.cancel = True
                    if j.status == "queued":
                        j.status = "cancelled"
                        j.message = "cancelled before start" if not j.failures else CANCEL_MSG
                        j.finished = time.time()
                    resp = j.resp
                    self._save()
                    break
            else:
                raise PanelError("no such active download")
        if resp is not None:
            # Closing can wait for a read already in progress. Acknowledge the
            # cancellation without making the browser wait for that read.
            threading.Thread(target=close_pull_stream, args=(resp,), daemon=True).start()
        return True

    def snapshot(self):
        with self.cv:
            history = [j.id for j in self.jobs if j.status not in ACTIVE_DOWNLOADS]
            recent = set(history[-20:])
            return [j.to_dict() for j in self.jobs if j.status in ACTIVE_DOWNLOADS or j.id in recent]

    def _awake(self, on):
        """Worker thread only (the Windows call is per thread)."""
        if on != self.awake:
            self.awake = on
            _set_keep_awake(on)

    def _next(self):
        with self.cv:
            while True:
                now = time.time()
                active = False
                for j in self.jobs:
                    if j.status == "queued":
                        active = True
                        if j.not_before <= now:
                            j.status = "running"
                            j.message = "starting" if not j.failures else "retrying (try %d)" % (j.failures + 1)
                            j.started = j.started or now
                            j.not_before = 0
                            j.samples.clear()
                            self._save()
                            self._awake(True)
                            return j
                self._awake(active)
                self.cv.wait(1.0)

    def _worker(self):
        while True:
            job = self._next()
            before = job.progress()
            job.retryable = False
            try:
                self._run(job)
            except Exception as e:  # keep the worker alive no matter what
                if job.status == "running":
                    job.status = "error"
                    job.message = "internal error: %s" % e
            with self.cv:
                if job.cancel:
                    job.status, job.message = "cancelled", CANCEL_MSG
                if job.status == "error" and job.retryable and not job.cancel:
                    if job.progress() > before:
                        job.failures = 0  # it was moving: start the count again
                    if job.failures < len(RETRY_WAITS):
                        wait = RETRY_WAITS[job.failures]
                        job.failures += 1
                        reason = job.message
                        job.status = "queued"
                        job.not_before = time.time() + wait
                        job.message = "retry %d/%d in %ds after: %s" % (job.failures, len(RETRY_WAITS), wait, reason)
                        self._save()
                        log_activity("pull-retry", job.model, job.message)
                        continue
                    job.message = "gave up after %d tries: %s" % (job.failures + 1, job.message)
                job.finished = job.finished or time.time()
                self._save()
            log_activity("pull", job.model, "%s: %s" % (job.status, job.message))

    def _run(self, job):
        try:
            resp = oll_stream("/api/pull", {"model": job.model, "stream": True}, timeout=120)
        except OllamaDown as e:
            job.status, job.message = "error", "Ollama unreachable: %s" % e
            job.retryable = True
            return
        except PanelError as e:
            job.status, job.message = "error", str(e)
            job.retryable = getattr(e, "status", 400) >= 500 and not FATAL_PULL_RE.search(str(e))
            return
        try:
            with self.cv:
                job.resp = resp
                if job.cancel:
                    return
            for raw in resp:
                try:
                    ev = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                record = None
                with self.cv:
                    if job.cancel:
                        break
                    if ev.get("error"):
                        job.status, job.message = "error", str(ev["error"])
                        job.retryable = not FATAL_PULL_RE.search(job.message)
                        return
                    st = ev.get("status", "")
                    job.message = st
                    dg, total, done = ev.get("digest"), ev.get("total"), ev.get("completed")
                    if isinstance(dg, str) and dg and type(total) is int and total > 0:
                        if dg not in job.layers:
                            record = dg
                        layer = job.layers.setdefault(dg, {"total": 0, "completed": 0})
                        layer["total"] = total
                        if type(done) is int:
                            layer["completed"] = max(0, min(done, total))
                        job.samples.append((time.monotonic(), job.progress()))
                    if st == "success":
                        job.status, job.message = "done", "success"
                        return
                if record:
                    try:
                        record_digest(job.model, record)
                    except OSError as e:
                        log_activity("pull", job.model, "could not record partial download: %s" % e)
            if job.cancel:
                job.status, job.message = "cancelled", CANCEL_MSG
            elif job.status == "running":
                job.status, job.message = "error", "stream ended before success"
                job.retryable = True
        except (OSError, ValueError, http.client.HTTPException) as e:
            if job.cancel:
                job.status, job.message = "cancelled", CANCEL_MSG
            else:
                job.status, job.message = "error", "connection error: %s" % e
                job.retryable = True
        finally:
            close_pull_stream(resp)
            with self.cv:
                job.resp = None


DOWNLOADS = None


# --------------------------------------------------------------------------
# leftovers: partial downloads and orphan blobs
# --------------------------------------------------------------------------
# Ollama (server/download.go) writes an in-progress blob as sha256-<hex>-partial and
# its parts as sha256-<hex>-partial-<n>; a finished blob is sha256-<hex>.
BLOB_RE = re.compile(r"^sha256-([0-9a-f]{64})$")
PART_RE = re.compile(r"^sha256-([0-9a-f]{64})-partial(?:-([0-9]{1,6}))?$")
DIGEST_RE = re.compile(r"^sha256:([0-9a-f]{64})$")
RECENT_S = 120
_pulls_lock = threading.Lock()
_leftover_lock = threading.Lock()


def record_digest(model, dg):
    m = DIGEST_RE.match(dg or "")
    if not m:
        return
    hx = m.group(1)
    with _pulls_lock:
        data = load_json("pulls.json", {})
        if not isinstance(data, dict):
            data = {}
        models = data.setdefault("models", {})
        lst = models.setdefault(model, [])
        if hx not in lst:
            lst.append(hx)
            save_json("pulls.json", data)


def digest_names():
    data = load_json("pulls.json", {})
    out = {}
    models = data.get("models") if isinstance(data, dict) else None
    for name, lst in (models or {}).items():
        if isinstance(lst, list):
            for hx in lst:
                if isinstance(hx, str) and name not in out.setdefault(hx, []):
                    out[hx].append(name)
    return out


def manifest_digests():
    """(set of referenced hex digests, number of manifests that could not be read)."""
    root = os.path.join(models_dir(), "manifests")
    refs, bad = set(), 0
    for dp, _dn, fns in os.walk(root, followlinks=False):
        for fn in fns:
            fp = os.path.join(dp, fn)
            try:
                with open(fp, "r", encoding="utf-8") as f:
                    mf = json.load(f)
                ds = []
                cfg = mf.get("config")
                if isinstance(cfg, dict) and cfg.get("digest"):
                    ds.append(cfg["digest"])
                for ly in mf.get("layers") or []:
                    if isinstance(ly, dict) and ly.get("digest"):
                        ds.append(ly["digest"])
                for d in ds:
                    m = DIGEST_RE.match(str(d))
                    if m:
                        refs.add(m.group(1))
            except (OSError, ValueError, AttributeError, TypeError):
                bad += 1
    return refs, bad


def _safe_file(blobs_real, name):
    """Full path of a regular, non-link file directly inside blobs, else None."""
    fp = os.path.join(blobs_real, name)
    try:
        if os.path.islink(fp) or not os.path.isfile(fp):
            return None
        real = os.path.realpath(fp)
        if os.path.dirname(real) != blobs_real or os.path.basename(real) != name:
            return None
        if not (BLOB_RE.match(name) or PART_RE.match(name)):
            return None
        return fp
    except OSError:
        return None


def scan_leftovers():
    blobs = os.path.join(models_dir(), "blobs")
    res = {"models_dir": models_dir(), "items": [], "total_bytes": 0, "manifest_errors": 0,
           "blobs_dir_found": os.path.isdir(blobs)}
    if not res["blobs_dir_found"]:
        return res
    blobs_real = os.path.realpath(blobs)
    refs, bad = manifest_digests()
    res["manifest_errors"] = bad
    names = digest_names()
    now = time.time()
    parts, orphans = {}, []
    for name in os.listdir(blobs_real):
        fp = _safe_file(blobs_real, name)
        if not fp:
            continue
        try:
            st = os.stat(fp)
        except OSError:
            continue
        pm = PART_RE.match(name)
        if pm:
            g = parts.setdefault(pm.group(1), {"files": [], "size": 0, "mtime": 0})
            g["files"].append(name)
            g["size"] += st.st_size
            g["mtime"] = max(g["mtime"], st.st_mtime)
            continue
        bm = BLOB_RE.match(name)
        if bm and bm.group(1) not in refs and bad == 0:
            orphans.append((bm.group(1), name, st))

    def item(kind, hx, files, size, mtime):
        nm = names.get(hx, [])
        return {"id": "%s:%s" % (kind, hx), "kind": kind, "digest": hx, "short": hx[:12], "models": nm,
                "model": nm[0] if nm else None, "files": sorted(files), "size": size,
                "mtime": datetime.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "age_s": max(0, now - mtime), "resumable": kind == "partial" and bool(nm)}
    for hx, g in parts.items():
        res["items"].append(item("partial", hx, g["files"], g["size"], g["mtime"]))
    for hx, name, st in orphans:
        res["items"].append(item("orphan", hx, [name], st.st_size, st.st_mtime))
    res["items"].sort(key=lambda i: (i["kind"], i["digest"]))
    res["total_bytes"] = sum(i["size"] for i in res["items"])
    res["recent_partial"] = any(i["kind"] == "partial" and i["age_s"] < RECENT_S for i in res["items"])
    return res


def delete_block_reason(scan):
    """Why deleting is refused right now, or None."""
    for j in DOWNLOADS.snapshot():
        if j["status"] in ("queued", "running"):
            return "A download is active or queued in this panel (%s). Cancel it or wait, then try again." % j["model"]
    if scan.get("recent_partial"):
        return ("A partial file was modified in the last %d seconds, so a download from elsewhere "
                "(for example the ollama command line) may be running. Wait and try again." % RECENT_S)
    if scan.get("manifest_errors"):
        return "%d manifest file(s) could not be read, so orphan blobs cannot be told apart safely." % scan["manifest_errors"]
    return None


def get_leftovers():
    sc = scan_leftovers()
    sc["blocked"] = delete_block_reason(sc) if sc["items"] or sc["manifest_errors"] else None
    sc["recent_s"] = RECENT_S
    return sc


def act_leftover_delete(body):
    if body.get("confirm") is not True:
        raise PanelError("confirmation required")
    one = body.get("id")
    if (one is None) == (body.get("all") is not True):
        raise PanelError("give either an id or all=true")
    if one is not None and not (isinstance(one, str) and re.match(r"^(partial|orphan):[0-9a-f]{64}$", one)):
        raise PanelError("invalid leftover id")
    with _leftover_lock, DOWNLOADS.cv:  # no pull can be queued while we delete
        sc = scan_leftovers()
        why = delete_block_reason(sc)
        if why:
            log_activity("leftover-delete", "", "refused: %s" % why)
            raise PanelError(why, 409)
        targets = [i for i in sc["items"] if body.get("all") is True or i["id"] == one]
        if one is not None and not targets:
            raise PanelError("that leftover is no longer present", 404)
        blobs_real = os.path.realpath(os.path.join(models_dir(), "blobs"))
        freed, n, skipped, failed = 0, 0, [], []
        for it in targets:
            if it["kind"] == "orphan" and it["age_s"] < RECENT_S:
                skipped.append(it["short"] + " (modified in the last %d s)" % RECENT_S)
                continue
            for name in it["files"]:
                fp = _safe_file(blobs_real, name)
                if not fp:
                    failed.append(name[:20])
                    continue
                if it["kind"] == "orphan":  # re-read the manifests right before deleting
                    refs, bad = manifest_digests()
                    if bad or it["digest"] in refs:
                        skipped.append(it["short"] + " (referenced by a manifest)")
                        continue
                try:
                    size = os.path.getsize(fp)
                    os.remove(fp)
                except OSError as e:
                    failed.append("%s: %s" % (name[:20], e))
                    continue
                freed += size
                n += 1
                log_activity("leftover-delete", it["model"] or "", "%s %s: freed %d bytes" % (it["kind"], name, size))
        msg = "deleted %d file(s), freed %s" % (n, freed)
        log_activity("leftover-delete-done", "", "%s; skipped %d, failed %d" % (msg, len(skipped), len(failed)))
        return {"ok": True, "deleted": n, "freed_bytes": freed, "skipped": skipped, "failed": failed,
                "message": msg + " bytes"}


def act_leftover_resume(body):
    one = body.get("id")
    if not (isinstance(one, str) and re.match(r"^partial:[0-9a-f]{64}$", one)):
        raise PanelError("invalid leftover id")
    names = digest_names().get(one.split(":")[1], [])
    if not names:
        raise PanelError("this partial download is not from this panel, so its model name is unknown; "
                         "type the name under Download to resume it")
    name = body.get("model") if body.get("model") in names else names[0]
    job = DOWNLOADS.add(name)
    log_activity("pull-queued", name, "job %d (resume from leftovers)" % job.id)
    return {"ok": True, "job": job.id, "model": name}


# --------------------------------------------------------------------------
# schedule guard
# --------------------------------------------------------------------------
def clean_schedules(items):
    if not isinstance(items, list) or len(items) > 50:
        raise PanelError("schedules must be a list (max 50)")
    out = []
    for it in items:
        if not isinstance(it, dict):
            raise PanelError("bad schedule entry")
        name = str(it.get("name", "")).strip()[:40]
        try:
            minute = int(it.get("minute"))
            win = int(it.get("window_min"))
        except (TypeError, ValueError):
            raise PanelError("minute and window_min must be integers")
        if not name:
            raise PanelError("schedule name is required")
        if not 0 <= minute <= 59:
            raise PanelError("minute must be 0-59")
        if not 0 <= win <= 29:
            raise PanelError("window_min must be 0-29")
        out.append({"name": name, "minute": minute, "window_min": win})
    return out


def guard_state(now=None):
    now = now or datetime.datetime.now()
    cur = now.minute + now.second / 60.0
    hits = []
    for s in get_schedules():
        diff = (cur - s["minute"] + 30) % 60 - 30  # signed minutes since the scheduled minute
        if -s["window_min"] <= diff <= s["window_min"]:
            when = ("in %d min" % round(-diff)) if diff < 0 else ("started %d min ago" % round(diff))
            occurrence = now - datetime.timedelta(minutes=diff)
            hits.append({"name": s["name"], "minute": s["minute"], "when": when,
                         "occurrence": occurrence.isoformat(timespec="minutes")})
    msg = None
    if hits:
        msg = "; ".join("%s runs at :%02d (%s)" % (h["name"], h["minute"], h["when"]) for h in hits)
    return {"active": bool(hits), "apps": hits, "message": msg}


# --------------------------------------------------------------------------
# actions
# --------------------------------------------------------------------------
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-/]*(:[A-Za-z0-9_.\-]+)?$")


def need_name(body, key="model"):
    n = body.get(key)
    if not isinstance(n, str) or not NAME_RE.match(n) or len(n) > 200:
        raise PanelError("invalid model name")
    return n


def norm_keep_alive(v):
    if v is None or v == "":
        v = get_settings()["keep_alive"]
    if isinstance(v, (int, float)):
        return int(v)
    v = str(v).strip()
    if re.match(r"^-?\d+$", v):
        return int(v)
    if re.match(r"^\d+(\.\d+)?(ms|s|m|h)$", v):
        return v
    raise PanelError("keep_alive must look like 5m, 1h, 0 or -1")


def act_load(body):
    name = need_name(body)
    ka = norm_keep_alive(body.get("keep_alive"))
    t0 = time.time()
    try:
        oll_ok("POST", "/api/generate", {"model": name, "prompt": "", "keep_alive": ka, "stream": False}, timeout=900)
    except (PanelError, OllamaDown) as e:
        log_activity("load", name, "error: %s" % e)
        raise
    res = "loaded in %.1fs, keep_alive=%s" % (time.time() - t0, ka)
    log_activity("load", name, res)
    return {"ok": True, "message": res}


def act_unload(body):
    name = need_name(body)
    try:
        oll_ok("POST", "/api/generate", {"model": name, "prompt": "", "keep_alive": 0, "stream": False}, timeout=60)
    except (PanelError, OllamaDown) as e:
        log_activity("unload", name, "error: %s" % e)
        raise
    log_activity("unload", name, "unloaded")
    return {"ok": True, "message": "unloaded"}


def act_delete(body):
    name = need_name(body)
    if body.get("confirm") != name:
        raise PanelError("type the exact model name to confirm deletion")
    try:
        oll_ok("DELETE", "/api/delete", {"model": name}, timeout=60)
    except (PanelError, OllamaDown) as e:
        log_activity("delete", name, "error: %s" % e)
        raise
    presets = load_json("presets.json", {})
    if isinstance(presets, dict) and name in presets:
        del presets[name]
        save_json("presets.json", presets)
    _ctx_cache.clear()
    log_activity("delete", name, "deleted")
    return {"ok": True, "message": "deleted"}


def act_pull(body):
    name = need_name(body)
    job = DOWNLOADS.add(name)
    log_activity("pull-queued", name, "job %d" % job.id)
    return {"ok": True, "job": job.id}


def act_pull_cancel(body):
    try:
        jid = int(body.get("id"))
    except (TypeError, ValueError):
        raise PanelError("id required")
    DOWNLOADS.cancel(jid)
    log_activity("pull-cancel", "", "job %d" % jid)
    return {"ok": True}


def clean_params(p):
    if not isinstance(p, dict):
        raise PanelError("parameters must be an object")
    spec = {"num_ctx": (int, 256, 4194304), "temperature": (float, 0, 5), "top_p": (float, 0, 1),
            "top_k": (int, 0, 1000), "num_predict": (int, -2, 1000000), "repeat_penalty": (float, 0, 5)}
    out = {}
    for k, v in p.items():
        if v is None or v == "":
            continue
        if k not in spec:
            raise PanelError("unsupported parameter: %s" % k)
        typ, lo, hi = spec[k]
        try:
            val = typ(v)
        except (TypeError, ValueError):
            raise PanelError("%s must be a number" % k)
        if not lo <= val <= hi:
            raise PanelError("%s must be between %s and %s" % (k, lo, hi))
        out[k] = val
    return out


def act_preset_create(body):
    name = need_name(body, "name")
    base = need_name(body, "base")
    if name == base:
        raise PanelError("preset name must differ from the base model")
    params = clean_params(body.get("parameters") or {})
    system = body.get("system")
    req = {"model": name, "from": base, "stream": False}
    if params:
        req["parameters"] = params
    if isinstance(system, str) and system.strip():
        req["system"] = system.strip()
    try:
        oll_ok("POST", "/api/create", req, timeout=300)
    except (PanelError, OllamaDown) as e:
        log_activity("preset-create", name, "error: %s" % e)
        raise
    presets = load_json("presets.json", {})
    if not isinstance(presets, dict):
        presets = {}
    presets[name] = {"base": base, "parameters": params, "system": req.get("system", ""),
                     "created": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    save_json("presets.json", presets)
    log_activity("preset-create", name, "from %s %s" % (base, json.dumps(params)))
    return {"ok": True, "message": "created %s" % name}


def act_preset_delete(body):
    name = need_name(body, "name")
    presets = load_json("presets.json", {})
    if not isinstance(presets, dict) or name not in presets:
        raise PanelError("not a recorded preset", 404)
    err = None
    try:
        st, obj = oll("DELETE", "/api/delete", {"model": name}, timeout=60)
        if st >= 400 and st != 404:
            err = obj.get("error") if isinstance(obj, dict) else str(obj)
    except OllamaDown as e:
        err = str(e)
    if err:
        log_activity("preset-delete", name, "error: %s" % err)
        raise PanelError("Ollama refused: %s" % err, 502)
    del presets[name]
    save_json("presets.json", presets)
    _ctx_cache.clear()
    log_activity("preset-delete", name, "deleted")
    return {"ok": True}


def act_settings(body):
    ka = norm_keep_alive(body.get("keep_alive"))
    s = get_settings()
    s["keep_alive"] = str(ka)
    save_json("settings.json", s)
    log_activity("settings", "", "keep_alive=%s" % ka)
    return {"ok": True, "settings": s}


# --------------------------------------------------------------------------
# starting Ollama from the panel (only when it is local and not running)
# --------------------------------------------------------------------------
_start_lock = threading.Lock()


def ollama_is_local(endpoint=None):
    host = (urllib.parse.urlsplit(endpoint or CFG["ollama"]).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def ollama_uses_default_port(endpoint=None):
    endpoint = endpoint or CFG["ollama"]
    try:
        parts = urllib.parse.urlsplit(endpoint)
        return ollama_is_local(endpoint) and parts.scheme == "http" and parts.port == 11434
    except ValueError:
        return False


def ollama_launcher():
    """How to start Ollama here: (argv, label), or None if it cannot be found.
    Windows prefers the tray app (it starts the server itself, as the Start menu does)."""
    if not ollama_is_local():
        return None
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            app = os.path.join(base, "Programs", "Ollama", "ollama app.exe")
            if os.path.isfile(app):
                return [app], "Ollama app"
    exe = shutil.which("ollama")
    if exe:
        return [exe, "serve"], "ollama serve"
    return None


def ollama_up_now():
    try:
        code, info = oll("GET", "/api/version", timeout=3)
        return code == 200 and isinstance(info, dict) and bool(info.get("version"))
    except OllamaDown:
        return False


WINDOWS_INSTALLER = "https://ollama.com/download/OllamaSetup.exe"
INSTALL_HOSTS = {"ollama.com", "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
INSTALL_LIMIT = 5 * 1024 ** 3
_install_lock = threading.Lock()
_install_state = {"phase": "idle"}


class InstallerRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl)
        if target.scheme != "https" or target.hostname not in INSTALL_HOSTS or "@" in target.netloc or target.port not in (None, 443):
            raise PanelError("The installer redirected outside Ollama's official download hosts.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def install_state():
    with _install_lock:
        return dict(_install_state)


def set_install_state(phase, **details):
    with _install_lock:
        _install_state.clear()
        _install_state.update(phase=phase, **details)


def download_windows_installer(path):
    opener = urllib.request.build_opener(InstallerRedirect())
    with opener.open(WINDOWS_INSTALLER, timeout=30) as response, open(path, "xb") as output:
        length = response.headers.get("Content-Length", "")
        total = int(length) if length.isdecimal() and len(length) < 12 else 0
        if total > INSTALL_LIMIT:
            raise PanelError("The installer exceeds the supported download size.")
        if total and total > shutil.disk_usage(os.path.dirname(path)).free:
            raise PanelError("Free up disk space for the Ollama installer and retry.")
        done = 0
        while chunk := response.read(1024 * 1024):
            done += len(chunk)
            if done > INSTALL_LIMIT:
                raise PanelError("The installer exceeds the supported download size.")
            output.write(chunk)
            set_install_state("downloading", completed=done, total=total)
        if not done or (total and done != total):
            raise PanelError("The installer download ended early. Try again.")


def verify_windows_installer(path):
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    script = ("$s = Get-AuthenticodeSignature -LiteralPath $env:LOCALLLM_INSTALLER_FILE; "
              "if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch '(?:^|,\\s*)O=Ollama Inc\\.(?:,|$)') { exit 1 }")
    result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                            env=dict(os.environ, LOCALLLM_INSTALLER_FILE=path), capture_output=True,
                            timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise PanelError("Windows could not verify a valid Ollama Inc. signature. Use the official download page.")


def run_windows_installer():
    try:
        with tempfile.TemporaryDirectory(prefix="localllm-ollama-") as directory:
            path = os.path.join(directory, "OllamaSetup.exe")
            download_windows_installer(path)
            set_install_state("verifying")
            verify_windows_installer(path)
            if ollama_up_now() or ollama_launcher():
                set_install_state("finished")
                return
            set_install_state("installing")
            # Keep the installer's normal UI and don't pass any unattended switches.
            if subprocess.Popen([path], cwd=directory).wait() != 0:
                raise PanelError("The installer was closed or did not finish.")
        set_install_state("finished")
    except (OSError, http.client.HTTPException, subprocess.SubprocessError, PanelError) as e:
        set_install_state("error", message=str(e))


def act_ollama_install(body):
    if body.get("confirm") is not True:
        raise PanelError("Confirm download and launch of the official Ollama installer.")
    if os.name != "nt" or not ollama_uses_default_port():
        raise PanelError("Use the official Ollama installation instructions for this setup.")
    if ollama_up_now() or ollama_launcher():
        raise PanelError("Ollama is already available. Use Start Ollama or Check again.", 409)
    with _install_lock:
        if _install_state["phase"] in ("downloading", "verifying", "installing"):
            raise PanelError("An Ollama installation is already in progress.", 409)
        _install_state.clear()
        _install_state.update(phase="downloading", completed=0, total=0)
    threading.Thread(target=run_windows_installer, daemon=True).start()
    return {"ok": True}


def act_ollama_connection(body):
    value = body.get("url")
    if not isinstance(value, str) or len(value) > 300 or any(c.isspace() or ord(c) < 32 for c in value.strip()):
        raise PanelError("Enter an Ollama server URL.")
    try:
        parts = urllib.parse.urlsplit(value.strip())
        valid = parts.scheme in ("http", "https") and parts.hostname and "@" not in parts.netloc and "\\" not in parts.netloc
        valid = valid and parts.port != 0 and parts.path in ("", "/") and not parts.query and not parts.fragment
    except ValueError:
        valid = False
    if not valid:
        raise PanelError("Use a server URL like http://127.0.0.1:11434 without credentials or a path.")
    endpoint = urllib.parse.urlunsplit((parts.scheme, parts.netloc, "", "", ""))
    code, info = oll("GET", "/api/version", timeout=4, endpoint=endpoint)
    if code != 200 or not isinstance(info, dict) or not isinstance(info.get("version"), str) or not info["version"]:
        raise PanelError("That address did not return an Ollama version.")
    with DOWNLOADS.cv:
        if any(j.status in ACTIVE_DOWNLOADS for j in DOWNLOADS.jobs):
            raise PanelError("Finish or cancel active downloads before switching servers.", 409)
        save_json("connection.json", {"url": endpoint})
        CFG["ollama"] = endpoint
        _ctx_cache.clear()
    return {"ok": True, "message": "Connected to Ollama " + info["version"]}


def act_ollama_start(body):
    if not _start_lock.acquire(blocking=False):
        raise PanelError("Ollama is already being started", 409)
    try:
        if ollama_up_now():
            return {"ok": True, "message": "Ollama is already running"}
        how = ollama_launcher()
        if not how:
            raise PanelError("cannot start Ollama from here: " + (
                "it is not on this PC (%s)" % CFG["ollama"] if not ollama_is_local()
                else "Ollama was not found; start it yourself"))
        argv, label = how
        kw = {"cwd": os.path.expanduser("~"), "stdin": subprocess.DEVNULL,
              "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
        if os.name == "nt":
            # Own process group, no console: it keeps running when the panel closes,
            # and its working folder is the home folder, so it never locks this project.
            kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        try:
            subprocess.Popen(argv, **kw)
        except OSError as e:
            log_activity("ollama_start", "", "error: %s" % e)
            raise PanelError("could not start Ollama: %s" % e, 500)
        t0 = time.time()
        while time.time() - t0 < 30:
            time.sleep(1)
            if ollama_up_now():
                res = "started (%s) in %.0fs" % (label, time.time() - t0)
                log_activity("ollama_start", "", res)
                return {"ok": True, "message": "Ollama " + res}
        log_activity("ollama_start", "", "launched (%s), not answering after 30s" % label)
        raise PanelError("Ollama was launched but is not answering yet; try Retry in a moment", 504)
    finally:
        _start_lock.release()


def act_schedules(body):
    items = clean_schedules(body.get("schedules"))
    save_json("schedules.json", items)
    log_activity("schedules", "", "%d entries" % len(items))
    return {"ok": True, "schedules": items}


# --------------------------------------------------------------------------
# OLLAMA_NOPRUNE: without it, Ollama deletes unfinished downloads and unused
# blobs every time its server starts (images.go "total unused blobs removed").
# --------------------------------------------------------------------------
_noprune_cache = {"t": 0, "v": None}
_TRUE_RE = re.compile(r"^(1|t|true|y|yes|on)$", re.I)


def _env_flag(v):
    return bool(v) and bool(_TRUE_RE.match(str(v).strip()))


def _noprune_configured():
    """Is OLLAMA_NOPRUNE set for processes started from now on (this process, or the
    Windows user/system environment)?"""
    if _env_flag(os.environ.get("OLLAMA_NOPRUNE")):
        return True
    if os.name != "nt":
        return False
    try:
        import winreg
        for root, sub in ((winreg.HKEY_CURRENT_USER, r"Environment"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            try:
                with winreg.OpenKey(root, sub) as k:
                    if _env_flag(winreg.QueryValueEx(k, "OLLAMA_NOPRUNE")[0]):
                        return True
            except OSError:
                pass
    except ImportError:
        pass
    return False


def _noprune_active():
    """What the running Ollama server uses, read from the "server config" line it logs on
    start (Windows: %LOCALAPPDATA%\\Ollama\\server.log). None when that cannot be read."""
    base = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not base:
        return None
    try:
        with open(os.path.join(base, "Ollama", "server.log"), "r", encoding="utf-8", errors="replace") as f:
            head = f.read(512 * 1024)
    except OSError:
        return None
    m = None
    for m in re.finditer(r"OLLAMA_NOPRUNE:([^\s\]]*)", head):
        pass
    if m is None:
        return None
    return _env_flag(m.group(1))


def noprune_state():
    now = time.time()
    if _noprune_cache["v"] is None or now - _noprune_cache["t"] > 30:
        _noprune_cache["v"] = {"active": _noprune_active(), "configured": _noprune_configured()}
        _noprune_cache["t"] = now
    return _noprune_cache["v"]


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------
def status():
    endpoint = CFG["ollama"]
    st = {"now": time.time(), "ollama_url": endpoint, "models_dir": models_dir(),
          "panel_version": VERSION, "guard": guard_state(), "settings": get_settings(),
          "downloads": DOWNLOADS.snapshot(), "gpu": gpu_info(), "noprune": noprune_state(),
          "installer": install_state(), "running": [], "ps_supported": False}
    connection = {"up": False, "version": None, "local": ollama_is_local(endpoint), "platform": sys.platform,
                  "custom": not ollama_uses_default_port(endpoint)}
    st["ollama"] = connection
    try:
        code, v = oll("GET", "/api/version", timeout=4, endpoint=endpoint)
        if code != 200 or not isinstance(v, dict) or not v.get("version"):
            raise OllamaDown("The address did not return an Ollama version.")
        connection.update(up=True, version=v["version"])
        code, ps = oll("GET", "/api/ps", timeout=6, endpoint=endpoint)
        running = []
        if code == 200:
            for m in ps.get("models", []):
                size = m.get("size") or 0
                vram = m.get("size_vram") or 0
                running.append({
                    "name": m.get("name") or m.get("model"), "size": size, "size_vram": vram,
                    "gpu_pct": round(100.0 * vram / size, 1) if size else None,
                    "context_length": m.get("context_length"), "expires_at": m.get("expires_at"),
                    "digest": (m.get("digest") or "")[:12]})
        st["running"] = running
        st["ps_supported"] = code == 200
    except OllamaDown as e:
        connection["error"] = str(e)
    if not connection["up"]:
        how = ollama_launcher() if connection["local"] else None
        connection.update(can_start=bool(how) and not connection["custom"], start_how=how[1] if how else None,
                          can_install=not connection["custom"] and os.name == "nt" and not how)
    return st


# --------------------------------------------------------------------------
# HTTP layer
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "LocalLLMPanel/" + VERSION

    def log_message(self, fmt, *args):
        pass

    # -- guards
    def _host_ok(self):
        host = (self.headers.get("Host") or "").lower()
        port = CFG["port"]
        return host in ("127.0.0.1:%d" % port, "localhost:%d" % port)

    def _send(self, code, obj=None, raw=None, ctype="application/json"):
        body = raw if raw is not None else json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") or ctype == "application/json" else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _err(self, code, msg):
        self._send(code, {"ok": False, "error": msg})

    # -- GET
    def do_GET(self):
        if not self._host_ok():
            return self._err(403, "bad Host header")
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        p = u.path
        try:
            if p in ("/", "/index.html"):
                with open(os.path.join(STATIC_DIR, "index.html"), "rb") as f:
                    return self._send(200, raw=f.read(), ctype="text/html")
            if not p.startswith("/api/panel/"):
                return self._err(404, "not found")
            r = p[len("/api/panel/"):]
            arg = lambda k, d="": (q.get(k) or [d])[0]  # noqa: E731
            if r == "status":
                return self._send(200, status())
            if r == "models":
                return self._send(200, {"models": list_models()})
            if r == "show":
                return self._send(200, show_model(need_name({"m": arg("name")}, "m")))
            if r == "disk":
                try:
                    total = sum(m.get("size") or 0 for m in oll_ok("GET", "/api/tags", timeout=4).get("models", []))
                except (OllamaDown, PanelError):
                    total = None
                return self._send(200, disk_info(total))
            if r == "leftovers":
                return self._send(200, get_leftovers())
            if r == "gpu":
                return self._send(200, gpu_info())
            if r == "search":
                return self._send(200, search_market(arg("q")))
            if r == "library":
                srt = arg("sort", "popular")
                if srt not in ("popular", "newest"):
                    return self._err(400, "sort must be popular or newest")
                return self._send(200, market_library(srt, refresh=arg("refresh") == "1"))
            if r == "tags":
                return self._send(200, market_tags(arg("name")))
            if r == "presets":
                return self._send(200, {"presets": load_json("presets.json", {})})
            if r == "schedules":
                return self._send(200, {"schedules": get_schedules()})
            if r == "activity":
                with _act_lock:
                    return self._send(200, {"activity": list(ACTIVITY)[::-1]})
            return self._err(404, "not found")
        except OllamaDown as e:
            return self._err(503, "Ollama unreachable: %s" % e)
        except PanelError as e:
            return self._err(e.status, str(e))
        except BrokenPipeError:
            return
        except Exception as e:
            return self._err(500, "internal error: %s" % e)

    # -- POST
    ACTIONS = {
        "load": act_load, "unload": act_unload, "delete": act_delete, "pull": act_pull,
        "pull_cancel": act_pull_cancel, "preset_create": act_preset_create,
        "leftover_delete": act_leftover_delete, "leftover_resume": act_leftover_resume,
        "preset_delete": act_preset_delete, "settings": act_settings, "schedules": act_schedules,
        "ollama_start": act_ollama_start, "ollama_install": act_ollama_install,
        "ollama_connection": act_ollama_connection,
    }

    def do_POST(self):
        if not self._host_ok():
            return self._err(403, "bad Host header")
        if self.headers.get("X-Panel") != "1":
            return self._err(403, "missing X-Panel header")
        if "application/json" not in (self.headers.get("Content-Type") or "").lower():
            return self._err(415, "Content-Type must be application/json")
        origin = self.headers.get("Origin")
        if origin and origin.lower() not in ("http://127.0.0.1:%d" % CFG["port"], "http://localhost:%d" % CFG["port"]):
            return self._err(403, "bad Origin")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._err(400, "bad Content-Length")
        if n <= 0 or n > 1024 * 1024:
            return self._err(400, "JSON body required (max 1 MB)")
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            return self._err(400, "invalid JSON")
        if not isinstance(body, dict):
            return self._err(400, "JSON body must be an object")
        p = urllib.parse.urlparse(self.path).path
        if not p.startswith("/api/panel/"):
            return self._err(404, "not found")
        r = p[len("/api/panel/"):]
        try:
            if r == "chat":
                return self._chat(body)
            fn = self.ACTIONS.get(r)
            if not fn:
                return self._err(404, "unknown action")
            return self._send(200, fn(body))
        except OllamaDown as e:
            return self._err(503, "Ollama unreachable: %s" % e)
        except PanelError as e:
            return self._err(e.status, str(e))
        except BrokenPipeError:
            return
        except Exception as e:
            return self._err(500, "internal error: %s" % e)

    def _chat(self, body):
        name = need_name(body)
        msgs = body.get("messages")
        if not isinstance(msgs, list) or not msgs or len(msgs) > 20:
            raise PanelError("messages required")
        clean = []
        for m in msgs:
            if not isinstance(m, dict) or m.get("role") not in ("system", "user", "assistant") \
                    or not isinstance(m.get("content"), str):
                raise PanelError("bad message")
            clean.append({"role": m["role"], "content": m["content"]})
        req = {"model": name, "messages": clean, "stream": True, "keep_alive": norm_keep_alive(body.get("keep_alive"))}
        resp = oll_stream("/api/chat", req, timeout=600)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        result = "ok"
        try:
            for raw in resp:
                self.wfile.write(raw if raw.endswith(b"\n") else raw + b"\n")
                self.wfile.flush()
                try:
                    ev = json.loads(raw.decode("utf-8", "replace"))
                    if ev.get("error"):
                        result = "error: %s" % ev["error"]
                except ValueError:
                    pass
        except (BrokenPipeError, ConnectionError, OSError):
            result = "client stopped"
        finally:
            try:
                resp.close()
            except Exception:
                pass
            log_activity("chat", name, result)
        self.close_connection = True


def main():
    global DOWNLOADS
    ap = argparse.ArgumentParser(description="Local web control panel for Ollama")
    ap.add_argument("--port", type=int, default=8788)
    ap.add_argument("--ollama", help="Ollama URL (default: saved address or " + DEFAULT_OLLAMA_URL + ")")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--models-dir", default=None, help="Ollama models dir (default: OLLAMA_MODELS or ~/.ollama/models)")
    ap.add_argument("--data-dir", default=None, help="panel state dir (default: ./data)")
    a = ap.parse_args()
    global DATA_DIR
    if a.data_dir:
        DATA_DIR = os.path.abspath(a.data_dir)
    if a.models_dir:
        CFG["models_dir"] = os.path.abspath(a.models_dir)
    CFG["port"] = a.port
    connection = load_json("connection.json", {})
    saved_url = connection.get("url") if isinstance(connection, dict) else None
    CFG["ollama"] = (a.ollama or (saved_url if isinstance(saved_url, str) else None) or DEFAULT_OLLAMA_URL).rstrip("/")
    os.makedirs(DATA_DIR, exist_ok=True)
    load_activity()
    DOWNLOADS = Downloads()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    srv.daemon_threads = True
    url = "http://127.0.0.1:%d/" % a.port
    print("LocalLLM Panel on %s (Ollama at %s). Ctrl+C to stop." % (url, CFG["ollama"]))
    if not ollama_up_now():
        print("Ollama is not running. The page offers a Start Ollama button." if ollama_launcher()
              else "Ollama is not running. Start it, then press Retry on the page.")
    sys.stdout.flush()
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()

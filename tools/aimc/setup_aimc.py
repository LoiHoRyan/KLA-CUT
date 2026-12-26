"""AI MC — cài model Ditto (ảnh + âm thanh -> video nói). Môi trường RIÊNG ~/.klacut/envs/aimc.

    <python>  setup_aimc.py plan                 # CHỈ LIỆT KÊ: dung lượng file trên Hugging Face, mã nguồn, ổ đĩa, GPU
    <python>  setup_aimc.py install --approved   # sau khi bạn duyệt

Không đụng .venv của KLACUT, ~/.klacut/envs/vieneu, ~/.klacut/envs/voicetrain (chỉ ĐỌC thư mục wheel của voicetrain
để cài PyTorch 2.8.0+cu128 không cần tải lại).
Nguồn: github.com/antgroup/ditto-talkinghead (Apache-2.0) · huggingface.co/digital-avatar/ditto-talkinghead.
KHÔNG tải 2 model InsightFace (det_10g.onnx, 2d106det.onnx — cấm thương mại); KLACUT thay bằng MediaPipe (Apache-2.0).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

REPO = "digital-avatar/ditto-talkinghead"
GH = "antgroup/ditto-talkinghead"
WANT_PREFIX = ("ditto_pytorch/", "ditto_cfg/v0.4_hubert_cfg_pytorch.pkl")
SKIP_NONCOMMERCIAL = ("det_10g.onnx", "2d106det.onnx")          # InsightFace: chỉ nghiên cứu phi thương mại
ROOT = Path(__file__).resolve().parents[2]                       # .../klacut (repo)
OUT = ROOT / "docs" / "ai-mc"


def home() -> Path:
    return Path(os.environ.get("KLACUT_HOME") or Path.home() / ".klacut")


def log(m: str) -> None:
    print(time.strftime("[%H:%M:%S] ") + m, flush=True)


def http_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "klacut-setup", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def hf_files(revision: str = "main") -> dict:
    tree = http_json(f"https://huggingface.co/api/models/{REPO}/tree/{revision}?recursive=1&expand=1")
    files = []
    for t in tree:
        if t.get("type") != "file":
            continue
        p = t["path"]
        if not p.startswith(WANT_PREFIX):
            continue
        lfs = t.get("lfs") or {}
        files.append({"path": p, "bytes": t.get("size") or lfs.get("size") or 0, "sha256": lfs.get("oid"),
                      "git_oid": t.get("oid"), "skip": Path(p).name in SKIP_NONCOMMERCIAL})
    info = http_json(f"https://huggingface.co/api/models/{REPO}/revision/{revision}")
    return {"revision": info.get("sha"), "license": (info.get("cardData") or {}).get("license"), "files": files}


def gh_source(dest: Path) -> dict:
    c = http_json(f"https://api.github.com/repos/{GH}/commits/main")
    sha = c["sha"]
    url = f"https://codeload.github.com/{GH}/zip/{sha}"
    req = urllib.request.Request(url, headers={"User-Agent": "klacut-setup"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    dest.mkdir(parents=True, exist_ok=True)
    (dest / f"ditto_{sha[:10]}.zip").write_bytes(data)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(dest)
        names = z.namelist()
    lic = next((n for n in names if n.rstrip("/").split("/")[-1].upper().startswith("LICENSE")), None)
    return {"commit": sha, "date": c["commit"]["committer"]["date"], "zip_bytes": len(data), "files": len(names),
            "license_file": lic, "dir": str(dest / names[0].split("/")[0])}


def gpu() -> str:
    try:
        return subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total,memory.used,memory.free",
                               "--format=csv,noheader"], capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception as e:
        return f"không đọc được: {e}"


def plan() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rep = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "python": sys.version.split()[0], "gpu": gpu()}
    wheels = home() / "envs" / "voicetrain_wheels"
    rep["torch_wheel_local"] = [f.name for f in wheels.glob("torch-2.8.0+cu128-*.whl")]
    rep["voicetrain_wheels_count"] = len(list(wheels.glob("*.whl")))
    rep["disk_free_gb"] = round(shutil.disk_usage(home()).free / 2**30, 1)
    try:
        rep["hf"] = hf_files()
        fs = rep["hf"]["files"]
        rep["hf"]["download_mb"] = round(sum(f["bytes"] for f in fs if not f["skip"]) / 1e6, 1)
        rep["hf"]["skipped_mb"] = round(sum(f["bytes"] for f in fs if f["skip"]) / 1e6, 1)
    except Exception as e:
        rep["hf_error"] = f"{type(e).__name__}: {e}"
    try:   # mã nguồn (vài MB, không phải model) — để kiểm tra trước khi cài
        rep["source"] = gh_source(ROOT.parent / "_acceptance" / "aimc" / "ditto_src")
    except Exception as e:
        rep["source_error"] = f"{type(e).__name__}: {e}"
    (OUT / "plan.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1)[:6000])
    return 0


REVISION = "e4a2f60328ee7c32af585ac4b3cce299e4c8e254"       # đã liệt kê & duyệt 04/11/2026
SRC_COMMIT = "c3e47eee2e626500017a0556b470d6d4182f85e8"
TORCH = "torch==2.8.0+cu128"
TORCH_INDEX = "https://download.pytorch.org/whl/cu128"
# Ghim phiên bản để pip KHÔNG phải dò ngược (lần 1 bị treo ở bước giải phụ thuộc): mediapipe 0.10.21 cần numpy<2 và
# tự kéo opencv-contrib-python (KHÔNG cài thêm opencv-python-headless — hai gói ghi đè cùng module cv2).
PKGS = ["numpy==1.26.4", "onnxruntime-gpu==1.23.2", "mediapipe==0.10.21", "jax==0.4.30", "jaxlib==0.4.30",
        "scipy==1.15.3", "einops", "filetype", "imageio", "imageio-ffmpeg", "tqdm", "psutil"]
PIP_NET = ["--timeout", "60", "--retries", "5", "--progress-bar", "off"]
# PyPI gốc (Fastly) trên mạng của bạn chỉ ~0,5 Mbps (đo 04/11/2026), mirror Huawei Cloud ~80 Mbps.
# Tải qua mirror rồi ĐỐI CHIẾU SHA-256 từng file với pypi.org (file khác 1 byte là dừng, không cài).
PIP_MIRROR = os.environ.get("KLACUT_PIP_MIRROR", "https://repo.huaweicloud.com/repository/pypi/simple")


def verify_against_pypi(whl: Path) -> dict:
    """So SHA-256 file tải từ mirror với số liệu chính thức của pypi.org."""
    name, version = whl.name.split("-")[:2]
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    with urllib.request.urlopen(url, timeout=60) as r:
        j = json.load(r)
    want = next((u["digests"]["sha256"] for u in j["urls"] if u["filename"] == whl.name), None)
    got = sha256(whl)
    if want is None:
        raise RuntimeError(f"pypi.org không có file {whl.name} — không cài file lạ từ mirror")
    if want != got:
        raise RuntimeError(f"SHA-256 KHÁC pypi.org: {whl.name} (mirror {got[:12]} ≠ pypi {want[:12]}) — dừng cài")
    return {"file": whl.name, "sha256_pypi_ok": True}


def run(cmd, env=None, check=True, tail=3000) -> subprocess.CompletedProcess:
    """Chạy lệnh, ghi TỪNG DÒNG ra log ngay khi có (biết đang làm gì, không treo im lặng)."""
    log("$ " + " ".join(map(str, cmd))[:400])
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         errors="replace")
    lines = []
    for line in p.stdout:
        line = line.rstrip()
        lines.append(line)
        print(time.strftime("[%H:%M:%S] ") + line[:300], flush=True)
    rc = p.wait()
    out = "\n".join(lines)
    if rc and check:
        raise RuntimeError(f"lệnh lỗi (mã {rc}): {' '.join(map(str, cmd[:6]))} …\n{out[-3000:]}")
    return subprocess.CompletedProcess(cmd, rc, out, "")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def env_dir() -> Path:
    return home() / "envs" / "aimc"


def model_dir() -> Path:
    return home() / "models" / "ditto"


def download_file(url: str, dest: Path, size: int, sha: str | None) -> dict:
    if dest.exists() and dest.stat().st_size == size and (not sha or sha256(dest) == sha):
        return {"file": dest.name, "bytes": size, "ok": True, "cached": True}
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "klacut-setup"})
    t, got, last = time.time(), 0, 0.0
    with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
            got += len(b)
            if time.time() - last > 15:
                last = time.time()
                log(f"   {dest.name}: {got / 1e6:.0f}/{size / 1e6:.0f} MB")
    if got != size:
        raise RuntimeError(f"{dest.name}: tải {got} byte, cần {size}")
    h = sha256(tmp)
    if sha and h != sha:
        tmp.unlink()
        raise RuntimeError(f"{dest.name}: SHA-256 không khớp Hugging Face — đã xóa file tải dở")
    tmp.replace(dest)
    return {"file": dest.name, "bytes": size, "sha256": h, "ok": True, "seconds": round(time.time() - t, 1)}


def install() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    env = env_dir()
    py = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    vt_wheels = home() / "envs" / "voicetrain_wheels"
    wheels = home() / "envs" / "aimc_wheels"
    st = {"started": time.strftime("%Y-%m-%dT%H:%M:%S"), "ok": False, "env": str(env), "models": str(model_dir()),
          "revision": REVISION, "source_commit": SRC_COMMIT, "steps": {}}
    t_all = time.time()
    try:
        base = getattr(sys, "_base_executable", None) or sys.executable
        free = shutil.disk_usage(home()).free / 2**30
        st["preflight"] = {"python": sys.version.split()[0], "base_python": base, "disk_free_gb": round(free, 1), "gpu": gpu()}
        if sys.version_info[:2] != (3, 10):
            raise RuntimeError(f"Cần Python 3.10 (đang {sys.version.split()[0]})")
        if free < 12:
            raise RuntimeError(f"Ổ đĩa còn {free:.1f} GB < 12 GB")
        torch_links = vt_wheels
        if not any(vt_wheels.glob("torch-2.8.0+cu128-*.whl")):
            # máy khác (cài từ Setup.exe): không có wheel torch sẵn -> tải từ kho chính thức PyTorch (cu128)
            torch_links = wheels
            st["torch_source"] = TORCH_INDEX
        else:
            st["torch_source"] = str(vt_wheels)
        # 1. venv
        t = time.time()
        if not py.exists():
            run([base, "-m", "venv", str(env)])
        st["steps"]["venv"] = round(time.time() - t, 1)
        # 2. tải gói (trừ torch: dùng wheel có sẵn) -> thư mục riêng, rồi cài không mạng
        t = time.time()
        wheels.mkdir(parents=True, exist_ok=True)
        before = {f.name for f in wheels.glob("*.whl")}
        if torch_links == wheels and not any(wheels.glob("torch-2.8.0+cu128-*.whl")):
            log(f"Tải PyTorch 2.8.0+cu128 (~2,5 GB) từ {TORCH_INDEX}")
            run([str(py), "-m", "pip", "download", "--disable-pip-version-check", *PIP_NET, "--index-url", TORCH_INDEX,
                 "--only-binary=:all:", "--no-deps", "-d", str(wheels), TORCH], tail=2500)
        run([str(py), "-m", "pip", "download", "--disable-pip-version-check", *PIP_NET, "--index-url", PIP_MIRROR,
             "--only-binary=:all:", "-d", str(wheels), "--find-links", str(torch_links), TORCH] + PKGS, tail=2500)
        got = sorted(wheels.glob("*.whl"))
        st["pip_mirror"] = PIP_MIRROR
        st["verified"] = []
        for f in got:
            if f.name.startswith("torch-"):
                continue                       # wheel torch có sẵn trên máy (đã dùng cho LoRA)
            st["verified"].append(verify_against_pypi(f))
            log(f"SHA-256 khớp pypi.org: {f.name}")
        st["wheels"] = [{"file": f.name, "mb": round(f.stat().st_size / 1e6, 1), "sha256": sha256(f),
                         "new": f.name not in before} for f in got]
        st["wheels_download_mb"] = round(sum(w["mb"] for w in st["wheels"] if not w["file"].startswith("torch-")), 1)
        st["steps"]["download_packages"] = round(time.time() - t, 1)
        t = time.time()
        run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "--no-index", "--find-links", str(torch_links),
             "--find-links", str(wheels), TORCH] + PKGS, tail=2500)
        st["steps"]["install"] = round(time.time() - t, 1)
        pc = run([str(py), "-m", "pip", "check"], check=False)
        st["pip_check"] = pc.stdout.strip()[-1500:]
        # 3. mã nguồn Ditto đúng commit đã kiểm
        t = time.time()
        src_root = model_dir() / "src"
        req = urllib.request.Request(f"https://codeload.github.com/{GH}/zip/{SRC_COMMIT}", headers={"User-Agent": "klacut-setup"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read()
        if src_root.exists():
            shutil.rmtree(src_root)
        src_root.mkdir(parents=True)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.extractall(src_root)
        st["source"] = {"zip_sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
                        "dir": str(next(src_root.iterdir()))}
        st["steps"]["source"] = round(time.time() - t, 1)
        # 4. trọng số (đúng revision, kiểm SHA-256; bỏ 2 file InsightFace)
        t = time.time()
        files = hf_files(REVISION)["files"]
        res = []
        for f in files:
            if f["skip"]:
                res.append({"file": f["path"], "skipped": "InsightFace — cấm thương mại, thay bằng MediaPipe"})
                continue
            log(f"Tải {f['path']} ({f['bytes'] / 1e6:.1f} MB)")
            r = download_file(f"https://huggingface.co/{REPO}/resolve/{REVISION}/{f['path']}",
                              model_dir() / "checkpoints" / f["path"], f["bytes"], f["sha256"])
            r["file"] = f["path"]
            res.append(r)
        st["model_files"] = res
        st["model_mb"] = round(sum(r.get("bytes", 0) for r in res) / 1e6, 1)
        st["steps"]["models"] = round(time.time() - t, 1)
        # 5. kiểm tra: import, CUDA, onnxruntime, mediapipe + nạp toàn bộ model Ditto (không render)
        t = time.time()
        worker = Path(__file__).with_name("ditto_worker.py")
        out = run([str(py), "-X", "utf8", str(worker), "--selftest", str(model_dir())], check=False, tail=4000)
        line = [l for l in out.stdout.splitlines() if l.startswith("@@")]
        st["selftest"] = json.loads(line[-1][2:]) if line else {"ok": False, "stderr": out.stderr[-3000:]}
        st["steps"]["selftest"] = round(time.time() - t, 1)
        if not st["selftest"].get("ok"):
            raise RuntimeError("Tự kiểm tra Ditto không đạt: " + str(st["selftest"])[:600])
        # 6. giấy phép gói đã cài
        lic = ("import json,importlib.metadata as md;r={}\n"
               "for d in md.distributions():\n m=d.metadata;n=m['Name']\n"
               " l=m.get('License-Expression') or (m.get('License') or '').split('\\n')[0][:60]\n"
               " c=[x.split('::')[-1].strip() for x in (m.get_all('Classifier') or []) if x.startswith('License')]\n"
               " r[n]={'version':d.version,'license':l or '; '.join(c)}\n"
               "print(json.dumps(r))")
        o = run([str(py), "-c", lic], tail=0)
        st["licenses"] = json.loads(o.stdout.strip().splitlines()[-1])
        st["ok"] = True
        return 0
    except Exception as e:
        st["error"] = f"{type(e).__name__}: {e}"
        log("LỖI: " + st["error"])
        return 1
    finally:
        st["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        st["seconds"] = round(time.time() - t_all, 1)
        env.mkdir(parents=True, exist_ok=True)
        txt = json.dumps(st, ensure_ascii=False, indent=1)
        (env / "klacut_status.json").write_text(txt, encoding="utf-8")
        (OUT / "install_status.json").write_text(txt, encoding="utf-8")
        print(json.dumps({k: v for k, v in st.items() if k not in ("wheels", "licenses", "model_files")},
                         ensure_ascii=False)[:4000])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["plan", "install"])
    ap.add_argument("--approved", action="store_true")
    a = ap.parse_args(argv)
    if a.mode == "plan":
        return plan()
    if not a.approved:
        print("Chưa có cờ --approved: không cài / không tải gì.")
        return 2
    return install()


if __name__ == "__main__":
    sys.exit(main())

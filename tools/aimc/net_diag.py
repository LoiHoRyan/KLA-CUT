"""Chẩn đoán tốc độ tải (chỉ đọc, tải thử vài giây rồi bỏ). Không in giá trị proxy đầy đủ (có thể chứa mật khẩu)."""
import json, os, socket, ssl, subprocess, sys, time, urllib.parse, urllib.request

def host_only(v):
    try:
        u = urllib.parse.urlparse(v if "://" in v else "http://" + v)
        return f"{u.scheme}://{u.hostname}:{u.port}" + (" (có user/pass)" if u.username else "")
    except Exception:
        return "?"

print("python", sys.version.split()[0], sys.executable)
print("== biến môi trường proxy ==")
for k in sorted(os.environ):
    if "proxy" in k.lower():
        print(" ", k, "=", host_only(os.environ[k]) if "no_proxy" not in k.lower() else os.environ[k][:200])
print("urllib getproxies:", {k: host_only(v) for k, v in urllib.request.getproxies().items()})
print("== pip config ==")
print(subprocess.run([sys.executable, "-m", "pip", "config", "list", "-v"], capture_output=True, text=True).stdout[-1500:])
print("== DNS ==")
for h in ("files.pythonhosted.org", "pypi.org", "huggingface.co", "cas-bridge.xethub.hf.co", "speed.cloudflare.com"):
    try:
        print(" ", h, sorted({a[4][0] for a in socket.getaddrinfo(h, 443)}))
    except Exception as e:
        print(" ", h, "LỖI", e)

def speed(name, url, secs=10, family=None):
    orig = socket.getaddrinfo
    if family:
        socket.getaddrinfo = lambda *a, **k: [x for x in orig(*a, **k) if x[0] == family]
    t = time.time(); n = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "klacut-netdiag"})
        with urllib.request.urlopen(req, timeout=20) as r:
            first = time.time() - t
            while time.time() - t < secs:
                b = r.read(1 << 16)
                if not b:
                    break
                n += len(b)
        dt = time.time() - t
        print(f"  {name}: {n/1e6:.1f} MB / {dt:.1f}s = {n/dt/1e6*8:.1f} Mbps (chờ byte đầu {first:.1f}s)", flush=True)
    except Exception as e:
        print(f"  {name}: LỖI {type(e).__name__}: {e}", flush=True)
    finally:
        socket.getaddrinfo = orig

FN = "onnxruntime_gpu-1.23.2-cp310-cp310-win_amd64.whl"
j = json.load(urllib.request.urlopen("https://pypi.org/pypi/onnxruntime-gpu/1.23.2/json", timeout=20))
u = next(x for x in j["urls"] if x["filename"] == FN)
path = urllib.parse.urlparse(u["url"]).path            # /packages/xx/yy/hash/file
print("sha256 PyPI:", u["digests"]["sha256"][:16], "…")
print("== tốc độ tải thử 10 giây / nguồn ==")
speed("PyPI gốc (Fastly)", u["url"])
for name, base in [("Aliyun", "https://mirrors.aliyun.com/pypi"), ("Tsinghua", "https://pypi.tuna.tsinghua.edu.cn"),
                   ("USTC", "https://mirrors.ustc.edu.cn/pypi"), ("Tencent", "https://mirrors.cloud.tencent.com/pypi"),
                   ("Huawei", "https://repo.huaweicloud.com/repository/pypi")]:
    speed(name, base + path)
HF = "digital-avatar/ditto-talkinghead/resolve/e4a2f60328ee7c32af585ac4b3cce299e4c8e254/ditto_pytorch/aux_models/hubert_streaming_fix_kv.onnx"
speed("HuggingFace", "https://huggingface.co/" + HF)
speed("hf-mirror.com", "https://hf-mirror.com/" + HF)

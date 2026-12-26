"""Client độc lập cho máy render LAN; không đổi engine hoặc dữ liệu dự án cũ."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
from pathlib import Path
import time
from urllib.parse import urlsplit
import uuid


def _save_task(path, state):
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class RenderClient:
    def __init__(self, token: str, base_url="http://127.0.0.1:8770", timeout=30):
        self.url = urlsplit(base_url)
        if self.url.scheme not in ("http", "https") or not self.url.hostname or self.url.username:
            raise ValueError("Địa chỉ server không hợp lệ")
        self.token, self.timeout = token.strip(), timeout
        if not self.token:
            raise ValueError("Chưa cấu hình token máy render")

    def request(self, method, path, body=None, headers=None, output=None):
        cls = http.client.HTTPSConnection if self.url.scheme == "https" else http.client.HTTPConnection
        conn = cls(self.url.hostname, self.url.port, timeout=self.timeout)
        hdr = {"Authorization": "Bearer " + self.token, **(headers or {})}
        try:
            conn.request(method, path, body=body, headers=hdr)
            r = conn.getresponse()
            if r.status >= 300:
                raise RuntimeError(f"Server trả HTTP {r.status}: {r.read(2048).decode('utf-8', 'replace')}")
            if output is not None:
                digest = hashlib.sha256()
                with Path(output).open("xb") as fh:
                    while chunk := r.read(1024 * 1024):
                        fh.write(chunk)
                        digest.update(chunk)
                if digest.hexdigest() != r.getheader("X-SHA256"):
                    raise RuntimeError("SHA-256 kết quả tải về không khớp")
                return {"sha256": digest.hexdigest()}
            return json.loads(r.read())
        finally:
            conn.close()

    def health(self):
        return self.request("GET", "/health")

    def gpu(self):
        return self.request("GET", "/gpu")

    def upload(self, path):
        path = Path(path)
        with path.open("rb") as fh:
            return self.request("POST", "/files", fh,
                                {"Content-Length": str(path.stat().st_size), "Content-Type": "application/octet-stream"})

    def submit(self, file_id, request_id):
        return self.request("POST", "/jobs", json.dumps({"file_id": file_id, "request_id": request_id}),
                            {"Content-Type": "application/json"})

    def status(self, job_id):
        return self.request("GET", "/jobs/" + job_id)

    def submit_job(self, body: dict):
        """Gửi job có tham số (vd. operation='tts_klacut_v2', params={text, seed}); request_id giữ để không tạo trùng."""
        return self.request("POST", "/jobs", json.dumps(body, ensure_ascii=False).encode("utf-8"),
                            {"Content-Type": "application/json"})

    def engines_state(self):
        return self.request("GET", "/engines/state")

    def release_gpu(self, reason: str, wait_s: float = 20.0):
        """Xin AI Render Server nhả model giọng khi an toàn (server tự kiểm tra hàng đợi / câu đang tạo)."""
        return self.request("POST", "/engines/release", json.dumps({"reason": reason[:200], "wait_s": float(wait_s)},
                                                                   ensure_ascii=False).encode("utf-8"),
                            {"Content-Type": "application/json"})

    def download(self, job_id, output):
        """Tải kết quả về file mới (không ghi đè) và kiểm SHA-256 theo header X-SHA256."""
        return self.request("GET", f"/jobs/{job_id}/result", output=output)


def main():
    parser = argparse.ArgumentParser(description="KLACUT: kiểm tra máy render, không chạy model AI")
    parser.add_argument("--url", default="http://127.0.0.1:8770")
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--file", type=Path, help="File thử truyền, không bắt buộc là video")
    parser.add_argument("--out", type=Path, default=Path("remote-render-checks"))
    args = parser.parse_args()
    client = RenderClient(args.token_file.read_text(encoding="utf-8"), args.url)
    print(json.dumps({"health": client.health(), "gpu": client.gpu()}, ensure_ascii=False, indent=2))
    if args.file:
        # Mỗi lần thử có thư mục mới; lưu task ID trước khi theo dõi để kiểm tra lại sau khi ngắt client.
        folder = args.out / uuid.uuid4().hex
        folder.mkdir(parents=True)
        uploaded = client.upload(args.file)
        request_id = uuid.uuid4().hex
        state = {"url": args.url, "file": uploaded, "request_id": request_id}
        state_path = folder / "task.json"
        _save_task(state_path, state)
        job = client.submit(uploaded["id"], request_id)
        state["job"] = job
        _save_task(state_path, state)
        deadline = time.monotonic() + 300
        while job["status"] in ("queued", "processing"):
            if time.monotonic() > deadline:
                raise TimeoutError(f"Hết thời gian chờ; task ID đã lưu trong {state_path}")
            time.sleep(0.5)
            job = client.status(job["id"])
        if job["status"] != "completed":
            raise RuntimeError(job["error"])
        result = client.request("GET", f"/jobs/{job['id']}/result", output=folder / "received.bin")
        with args.file.open("rb") as fh:
            digest = hashlib.sha256()
            while chunk := fh.read(1024 * 1024):
                digest.update(chunk)
        if result["sha256"] != digest.hexdigest() or uploaded["sha256"] != digest.hexdigest():
            raise RuntimeError("File đi/về không khớp SHA-256")
        print(json.dumps({"transfer": "PASS", "job_id": job["id"], "folder": str(folder), **result}, indent=2))


if __name__ == "__main__":
    main()

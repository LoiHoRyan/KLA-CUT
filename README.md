# KLACUT

**KLACUT** (`v1.0.0`) là phần mềm dựng video đa thể loại (vlog, review, clip nhảy, tự sự, khám phá, thể thao) viết bằng Python & PySide6, hỗ trợ cả **Desktop GUI**, **CLI**, và **MCP Server** để coding agent điều khiển trực tiếp quy trình dựng video.

## Cấu trúc mã nguồn

- `klacut/` — Gói chính chứa core timeline, project session, exporter, hiệu ứng, phụ đề AI, VoiceStudio, QuickEdit, SmartScene và MCP server (`klacut.mcp_server`).
- `klacut/gui/` — Giao diện desktop PySide6 (`klacut.gui.app`), media cache, timeline widget, inspector, dialogs, thư viện hiệu ứng/bộ lọc/chuyển cảnh và asset đi kèm.
- `klacut/remotion_runtime/` — Runtime template hỗ trợ motion graphics.
- `tools/aimc/` — Bộ script worker & chẩn đoán AI MC (`setup_aimc.py`, `ditto_worker.py`, `chup_aimc.py`, `net_diag.py`, `nghiem_thu.py`).
- `main.py` — File khởi chạy nhanh cho cả GUI và CLI.
- `DOC_TRUOC_KHI_DUNG.txt` — Ghi chú cấu hình và tải các thành phần nặng (CUDA, Whisper, VieNeu, Ollama, AI MC Ditto).

## Cài đặt môi trường phát triển

> Yêu cầu: **Python 3.10+** và **FFmpeg** có sẵn trong `PATH` (hoặc cấu hình trong máy). Các model AI / DLL nặng không đi kèm trong repository này.

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

Hoặc cài ở chế độ editable để dùng lệnh `klacut` / `klacut-gui`:

```bash
pip install -e .
```

## Cách chạy

- **Mở giao diện Desktop (GUI):**
  ```bash
  python main.py
  # hoặc
  python -m klacut gui
  ```
- **Chạy qua CLI:**
  ```bash
  python -m klacut --help
  python -m klacut commands
  python -m klacut doctor
  ```
- **Chạy MCP Server (stdio JSON-RPC 2.0):**
  ```bash
  python -m klacut.mcp_server --project D:\clips\du_an_1
  ```

## Lưu ý

- Nếu máy dùng NVIDIA GPU để tăng tốc Whisper/ONNX, có thể cài thêm `onnxruntime-gpu` và thư viện CUDA 12 / cuDNN 9 theo nhu cầu.
- Thư mục `.klacut/` lưu cấu hình, model tải thêm và logs cục bộ (được bỏ qua trong `.gitignore`).

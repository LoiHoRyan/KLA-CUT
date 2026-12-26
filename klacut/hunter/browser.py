"""Phase C2 — tìm kiếm CÔNG KHAI bằng trình duyệt (Playwright điều khiển Microsoft Edge có sẵn trên máy).

Nguyên tắc (không đổi):
- Hồ sơ trình duyệt RIÊNG của KLACUT (~/.klacut/browser_profile), cửa sổ hiện ra cho bạn thấy; không đọc cookie / mật
  khẩu của trình duyệt bạn.
- KHÔNG đăng nhập hộ, KHÔNG nhập mật khẩu, KHÔNG kéo/giải CAPTCHA, KHÔNG đóng hộp đăng nhập để đọc tiếp. Gặp CAPTCHA hoặc
  tường đăng nhập -> dừng nguồn đó, báo rõ 'captcha' / 'can_dang_nhap'.
- Ít lượt: tối đa vài cụm tìm mỗi lần, nghỉ 4–7 giây giữa các cụm, cuộn tối đa 2 lần.
Thăm dò thật 04/11/2026 (docs/media-hunter-phase-c2-report.md): TikTok tab 'Top' trả kết quả không cần đăng nhập (tab
'Video' hiện CAPTCHA thanh trượt); Instagram, Pinterest, Shopee, Taobao, Xiaohongshu đòi đăng nhập."""
from __future__ import annotations

import random
import re
import time
from pathlib import Path
from urllib.parse import quote

CAPTCHA = re.compile(r"(kéo thanh trượt|drag the slider|verify to continue|xác minh để tiếp tục|captcha|安全验证|拖动滑块)", re.I)
TT_LINK = re.compile(r"https?://(?:www\.)?tiktok\.com/@([^/?#]+)/video/(\d+)")


class Blocked(RuntimeError):
    """Nền tảng chặn tìm kiếm tự động: kind = 'captcha' | 'can_dang_nhap' | 'loi_trang'."""

    def __init__(self, kind: str, msg: str):
        super().__init__(msg)
        self.kind = kind


def available() -> tuple[bool, str]:
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False, "Chưa có Playwright (cài: .venv\\Scripts\\python.exe -m pip install playwright==1.49.1)"
    return True, ""


def profile_dir() -> Path:
    from ..util import home_dir
    d = home_dir() / "browser_profile"
    d.mkdir(parents=True, exist_ok=True)
    return d


class Browser:
    """Một cửa sổ Edge cho cả lượt tìm (mở 1 lần, đóng khi xong). Dùng trong 1 luồng duy nhất."""

    def __init__(self, channel: str = "msedge", headless: bool = False):
        ok, why = available()
        if not ok:
            raise RuntimeError(why)
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        try:
            self.ctx = self._pw.chromium.launch_persistent_context(
                str(profile_dir()), channel=channel, headless=headless, locale="vi-VN",
                viewport={"width": 1200, "height": 860})
        except Exception as e:
            self._pw.stop()
            raise RuntimeError(f"Không mở được Microsoft Edge qua Playwright: {str(e)[:200]}")
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self._last = 0.0

    def _pace(self):
        wait = 4.0 + random.random() * 3.0 - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def close(self):
        for f in (lambda: self.ctx.close(), lambda: self._pw.stop()):
            try:
                f()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False

    # ------------------------------------------------------------------ TikTok
    def tiktok_search(self, query: str, n: int = 12, scrolls: int = 2) -> list[dict]:
        """Tab 'Top' của trang tìm kiếm TikTok (công khai). -> [{url, source_id, author, text}] theo thứ tự trang."""
        self._pace()
        pg = self.page
        pg.goto(f"https://www.tiktok.com/search?q={quote(query)}", wait_until="domcontentloaded", timeout=45000)
        pg.wait_for_timeout(6500)
        out: dict[str, dict] = {}
        for i in range(scrolls + 1):
            body = pg.inner_text("body")[:4000]
            if CAPTCHA.search(body) or pg.locator("[id*=captcha], [class*=captcha]").count():
                if out:
                    break                                 # đã có kết quả trước khi bị hỏi -> dùng phần đã có, dừng
                raise Blocked("captcha", "TikTok hiện CAPTCHA — KLACUT không giải hộ; thử lại sau hoặc dán link")
            if "vấn đề với máy chủ" in body or "something went wrong" in body.lower():
                if not out:
                    raise Blocked("loi_trang", "TikTok báo 'Đã xảy ra lỗi' với tìm kiếm tự động — thử lại sau")
                break
            for a in pg.eval_on_selector_all("a[href*='/video/']", "els => els.map(e => [e.href, (e.innerText || '')"
                                                                     ".slice(0, 300), (e.closest('div[class*=\"DivItemContainer\"]')"
                                                                     " || e.parentElement || e).innerText.slice(0, 400)])"):
                m = TT_LINK.match(a[0])
                if m and m.group(2) not in out:
                    out[m.group(2)] = {"url": f"https://www.tiktok.com/@{m.group(1)}/video/{m.group(2)}",
                                       "source_id": m.group(2), "author": m.group(1),
                                       "text": re.sub(r"\s+", " ", a[2] or a[1] or "").strip()[:300]}
            if len(out) >= n or i == scrolls:
                break
            pg.mouse.wheel(0, 1600)
            pg.wait_for_timeout(2500)
        if not out:
            raise Blocked("khong_co_ket_qua", "Trang tìm kiếm TikTok không trả kết quả cho cụm này")
        return list(out.values())[:n]


# ------------------------------------------------------------------ Phase C2: Instagram / Facebook (bạn tự đăng nhập)
STOP_META = re.compile(r"(checkpoint|xác minh danh tính|confirm it's you|we suspect automated|hoạt động bất thường|"
                       r"tạm thời bị chặn|temporarily blocked|try again later|thử lại sau)", re.I)
LOGIN_PAGES = {"facebook": "https://www.facebook.com/", "instagram": "https://www.instagram.com/",
               "pinterest": "https://www.pinterest.com/login/", "1688": "https://login.1688.com/",
               "shopee": "https://shopee.vn/buyer/login", "tiktok": "https://www.tiktok.com/"}
_GRID_JS = """(pat) => {
  const re = new RegExp(pat);
  const out = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const m = a.href.match(re);
    if (!m) continue;
    let box = a, img = null;
    for (let i = 0; i < 8 && box; i++) {
      img = [...box.querySelectorAll('img')].map(e => [e.currentSrc || e.src || '', e.naturalWidth || e.width || 0, e.alt || ''])
            .filter(x => x[0] && x[1] >= 120).sort((p, q) => q[1] - p[1])[0];
      if (img) break;
      box = box.parentElement;
    }
    const svg = [...a.querySelectorAll('svg[aria-label]')].map(s => s.getAttribute('aria-label')).join(' ');
    out.push({url: m[0], id: m[1] || '', img: img ? img[0] : '', alt: img ? img[2].slice(0, 400) : '',
              icon: svg, text: (a.innerText || '').replace(/\\s+/g, ' ').slice(0, 200)});
  }
  return out;
}"""


# Lưới Instagram: mỗi ô là 1 thẻ <a> CHỨA ảnh của chính bài đó -> chỉ lấy ảnh trong thẻ (không leo lên khung cha: dễ lấy
# nhầm ảnh bài bên cạnh — lỗi đã gặp ở lần chạy thật đầu tiên 04/11/2026)
_IG_JS = """() => [...document.querySelectorAll('a[href]')].map(a => {
  const m = a.href.match(/instagram\\.com\\/(?:[^\\/?#]+\\/)?(reel|p)\\/([A-Za-z0-9_-]+)/);
  if (!m) return null;
  const img = a.querySelector('img');
  const svg = [...a.querySelectorAll('svg[aria-label]')].map(s => s.getAttribute('aria-label')).join(' ');
  return {url: m[0], id: m[2], img: img ? (img.currentSrc || img.src || '') : '', alt: img ? (img.alt || '').slice(0, 400) : '',
          icon: svg + (m[1] === 'reel' ? ' reel' : ''), text: ''};
}).filter(x => x && x.img)"""


def instagram_search(self, query: str, n: int = 24, scrolls: int = 2) -> list[dict]:
    """Instagram (cần bạn đã đăng nhập trong cửa sổ KLACUT): trang tìm theo từ khóa / hashtag -> lưới bài (ảnh / reel)."""
    self._pace()
    pg = self.page
    q = query.strip()
    pg.goto(f"https://www.instagram.com/explore/search/keyword/?q={quote(q)}", wait_until="domcontentloaded", timeout=45000)
    pg.wait_for_timeout(6500)
    if "/accounts/login" in pg.url:
        raise Blocked("can_dang_nhap", "Instagram yêu cầu đăng nhập — bấm 'Đăng nhập nguồn…' và tự đăng nhập Instagram")
    out: dict[str, dict] = {}
    for i in range(scrolls + 1):
        body = pg.inner_text("body")[:4000]
        if STOP_META.search(body) or "challenge" in pg.url:
            if out:
                break
            raise Blocked("captcha", "Instagram yêu cầu xác minh / tạm chặn — KLACUT dừng, không xử lý hộ")
        for x in pg.evaluate(_IG_JS):
            if x["id"] and x["id"] not in out:
                video = bool(re.search(r"(clip|reel|thước phim|video)", x["icon"], re.I)) or "/reel/" in x["url"]
                out[x["id"]] = {"url": f"https://www.instagram.com/p/{x['id']}/", "source_id": x["id"], "thumb": x["img"],
                                "text": x["alt"] or x["text"], "kind": "video" if video else "image"}
        if len(out) >= n or i == scrolls:
            break
        pg.mouse.wheel(0, 2200)
        pg.wait_for_timeout(3000)
    if not out:
        raise Blocked("khong_co_ket_qua", "Instagram không trả kết quả cho cụm này")
    return list(out.values())[:n]


def facebook_search(self, query: str, n: int = 20, scrolls: int = 2) -> list[dict]:
    """Facebook (đã đăng nhập): thử trang tìm video kiểu 'Watch' (có link video trong trang). Không thấy link -> báo rõ."""
    self._pace()
    pg = self.page
    out: dict[str, dict] = {}
    pat = r"facebook\.com/(?:reel/(\d+)|watch/?\?v=(\d+)|[^/?#]+/videos/(?:[^/?#]+/)?(\d+))"
    for url in (f"https://www.facebook.com/watch/search/?q={quote(query)}",
                f"https://www.facebook.com/search/videos/?q={quote(query)}"):
        pg.goto(url, wait_until="domcontentloaded", timeout=45000)
        pg.wait_for_timeout(7000)
        if "/login" in pg.url:
            raise Blocked("can_dang_nhap", "Facebook yêu cầu đăng nhập — bấm 'Đăng nhập nguồn…'")
        for i in range(scrolls + 1):
            body = pg.inner_text("body")[:4000]
            if STOP_META.search(body) or "checkpoint" in pg.url:
                if out:
                    break
                raise Blocked("captcha", "Facebook yêu cầu xác minh / tạm chặn — KLACUT dừng")
            for x in pg.evaluate(_GRID_JS.replace("m[1] || ''", "m[1] || m[2] || m[3] || ''"), pat):
                if x["id"] and x["id"] not in out:
                    out[x["id"]] = {"url": "https://www." + x["url"] if not x["url"].startswith("http") else x["url"],
                                    "source_id": x["id"], "thumb": x["img"], "text": x["alt"] or x["text"], "kind": "video"}
            if len(out) >= n or i == scrolls:
                break
            pg.mouse.wheel(0, 2200)
            pg.wait_for_timeout(3000)
        if out:
            break
    if not out:
        raise Blocked("khong_doc_duoc", "Facebook hiện kết quả nhưng không đưa link video vào trang (giao diện mới) — "
                                        "chưa đọc tự động được; dùng dán link")
    return list(out.values())[:n]


Browser.instagram_search = instagram_search
Browser.facebook_search = facebook_search


def open_login_window(sites: list[str] | None = None, on_open=None) -> None:
    """Mở hồ sơ Edge riêng của KLACUT với các trang để BẠN TỰ đăng nhập; chờ tới khi bạn đóng cửa sổ."""
    ok, why = available()
    if not ok:
        raise RuntimeError(why)
    from playwright.sync_api import sync_playwright
    urls = [LOGIN_PAGES[s] for s in (sites or list(LOGIN_PAGES)) if s in LOGIN_PAGES]
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(profile_dir()), channel="msedge", headless=False, locale="vi-VN",
                                                    no_viewport=True, args=["--start-maximized"])
        first = ctx.pages[0] if ctx.pages else ctx.new_page()
        for i, u in enumerate(urls):
            try:
                (first if i == 0 else ctx.new_page()).goto(u, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                pass
        if on_open:
            on_open()
        closed = []
        ctx.on("close", lambda *_: closed.append(1))
        while not closed and ctx.pages:
            try:
                ctx.pages[0].wait_for_timeout(1000)
            except Exception:
                break
        try:
            ctx.close()
        except Exception:
            pass

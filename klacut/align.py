"""Căn kịch bản/lời có sẵn vào mốc thời gian Whisper nghe được.

Phụ đề lấy ĐÚNG CHỮ trong kịch bản (không sai chính tả tên riêng), còn thời gian lấy theo giọng thật.
Thuật toán: gióng hàng 2 chuỗi từ (quy hoạch động kiểu Needleman-Wunsch), so khớp không phân biệt dấu,
chấp nhận sai 1 ký tự; từ không khớp được nội suy theo hai từ khớp kề bên.
"""
from __future__ import annotations

import re
import unicodedata


def clean(w: str) -> str:
    return re.sub(r"[^\w%]", "", w.lower(), flags=re.U)


def strip_marks(w: str) -> str:
    w = unicodedata.normalize("NFD", clean(w)).replace("đ", "d")
    return "".join(c for c in w if unicodedata.category(c) != "Mn")


def _lev1(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] <= 1


def score(a: str, b: str) -> int:
    if not a or not b:
        return -2
    if a == b:
        return 3
    sa, sb = strip_marks(a), strip_marks(b)
    if sa == sb:
        return 2
    if max(len(sa), len(sb)) >= 3 and _lev1(sa, sb):
        return 1
    return -2


def parse_script(text: str) -> list[list[str]]:
    """Mỗi dòng không rỗng = 1 câu phụ đề. Dòng [Nhãn] bị bỏ qua."""
    lines = []
    for raw in text.splitlines():
        l = raw.strip()
        if not l or (l.startswith("[") and l.endswith("]")):
            continue
        ws = l.split()
        if ws:
            lines.append(ws)
    return lines


def align(script_words: list[str], asr: list[dict]) -> tuple[list[dict], int]:
    """Trả về (danh sách {w,s,e} theo chữ kịch bản, số chữ khớp được)."""
    L = [clean(w) for w in script_words]
    A = [clean(w["w"]) for w in asr]
    n, m = len(L), len(A)
    if n == 0:
        return [], 0
    if m == 0:
        raise RuntimeError("Chưa có mốc thời gian giọng nói (chạy captions_generate trước)")
    if n * m > 9_000_000:
        raise RuntimeError("Kịch bản/video quá dài để căn một lần; hãy căn theo từng clip")
    G = -1
    D = [[0] * (m + 1) for _ in range(n + 1)]
    P = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        D[i][0], P[i][0] = i * G, 1
    for j in range(1, m + 1):
        D[0][j], P[0][j] = j * G, 2
    for i in range(1, n + 1):
        Li, Di, Dp, Pi = L[i - 1], D[i], D[i - 1], P[i]
        for j in range(1, m + 1):
            a = Dp[j - 1] + score(Li, A[j - 1])
            b = Dp[j] + G
            c = Di[j - 1] + G
            if a >= b and a >= c:
                Di[j], Pi[j] = a, 0
            elif b >= c:
                Di[j], Pi[j] = b, 1
            else:
                Di[j], Pi[j] = c, 2
    match: list[int | None] = [None] * n
    i, j = n, m
    while i > 0 and j > 0:
        k = P[i][j]
        if k == 0:
            if score(L[i - 1], A[j - 1]) > 0:
                match[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif k == 1:
            i -= 1
        else:
            j -= 1
    S: list[float | None] = [asr[match[k]]["s"] if match[k] is not None else None for k in range(n)]
    E: list[float | None] = [asr[match[k]]["e"] if match[k] is not None else None for k in range(n)]
    known = [k for k in range(n) if S[k] is not None]
    if not known:
        raise RuntimeError("Kịch bản không khớp với giọng nói (sai video hoặc sai ngôn ngữ?)")
    for k in range(n):
        if S[k] is None:
            prev = max((q for q in known if q < k), default=None)
            nxt = min((q for q in known if q > k), default=None)
            if prev is not None and nxt is not None:
                a, b = E[prev], S[nxt]
                span = max(0.05, b - a)
                step = span / (nxt - prev)
                S[k] = a + step * (k - prev - 1) + 0.01
                E[k] = S[k] + step * 0.9
            elif nxt is not None:
                S[k] = max(0.0, S[nxt] - 0.3 * (nxt - k))
                E[k] = S[k] + 0.28
            else:
                S[k] = E[prev] + 0.3 * (k - prev - 1) + 0.02
                E[k] = S[k] + 0.28
    out = []
    t_last = -1.0
    for k in range(n):
        s = max(float(S[k]), t_last + 0.02)
        e = max(float(E[k]), s + 0.08)
        out.append({"w": script_words[k], "s": round(s, 3), "e": round(e, 3)})
        t_last = s
    return out, sum(1 for x in match if x is not None)


def items_from_lines(lines: list[list[str]], words: list[dict], max_words: int = 10) -> list[dict]:
    """Mỗi dòng kịch bản thành 1 (hoặc vài, nếu dài) mục phụ đề, giữ mốc từng chữ."""
    items, k = [], 0
    for ws in lines:
        seg = words[k:k + len(ws)]
        k += len(ws)
        n_chunks = max(1, -(-len(seg) // max_words))          # chia đều, không để dòng cuối quá ngắn
        size = -(-len(seg) // n_chunks)
        for c in range(0, len(seg), size):
            part = seg[c:c + size]
            items.append({"start": part[0]["s"], "end": round(max(w["e"] for w in part), 3),
                          "text": " ".join(w["w"] for w in part), "words": [dict(w) for w in part]})
    return items

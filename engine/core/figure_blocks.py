"""PDF 그림·도해 블록 (intent 2026-12-01 PDF변환품질개선 1단계 6·7번).

쪽에서 그림·도해 영역을 찾아 양식/흐름도/도표/장식으로 나누고, 장식이 아니면
본문 그 자리에 도해 블록(글자 + 그림 연결)을 넣는다. 영역 안 글자는 본문 흐름에서 빼
블록 안에 둔다 — 흐름도 글자가 본문 문단이나 가짜 표로 흩어지지 않게 하기 위해서다.

    > [도해 p.14 — 흐름도]
    > 글자: 개설은행 / 통지은행 매입은행 / 2 L/C 개설 신청 / …
    > ![p14-1](<{{IMG_DIR}}/p14_1.png>)

순서·방향 해석은 2단계(Vision)에서 한다. 1단계에서는 STEP n 으로 표시된 일렬 흐름만 순서 목록으로 만든다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from core import layout_regions as lr

IMG_DIR_TOKEN = "{{IMG_DIR}}"            # batch_runner 가 '<MD파일명>_images' 로 바꾼다
PLACEHOLDER_RE = re.compile(r"\[\[FIG:(\d+):(\d+)\]\]")

KIND_FORM, KIND_FLOW, KIND_CHART, KIND_DECOR = "양식", "흐름도", "도표", "장식"

_MIN_AREA = 0.04        # 쪽 면적의 4% 미만은 아이콘·장식으로 보고 건너뛴다
_MAX_AREA = 0.70        # 70% 이상은 쪽 전체 배경 — 블록으로 빼지 않는다
_RENDER_DPI = 150
_DECOR_MAX_ITEMS = 2
_DECOR_MAX_CHARS = 60
_FORM_MIN_OCR_CHARS = 80
_FLOW_MIN_ITEMS = 4
_FLOW_MAX_ITEM_CHARS = 25
_STEP_RE = re.compile(r"^(?:STEP|Step|step|단계)\.?$")
_ARROW_RE = re.compile(r"[→▶➜➔⇒➡]")


@dataclass
class Figure:
    page_no: int
    index: int                                   # 쪽 안 순번(1부터)
    rect: tuple[float, float, float, float]
    is_raster: bool = False                      # PDF 에 든 그림 파일이 영역 대부분을 차지
    has_table: bool = False                      # 영역 분류가 같은 자리를 표로도 봄
    items: list[tuple[str, tuple]] = field(default_factory=list)   # (글자, 좌표) — 글자 레이어
    words: list[tuple] = field(default_factory=list)               # get_text("words") 가운데 영역 안 낱말
    ocr_text: str = ""
    png: bytes = b""
    kind: str = ""
    flow: list[str] = field(default_factory=list)                  # 일렬 흐름 순서 목록
    caption: str = ""                                              # 그림 제목(그림 제목 줄 또는 바로 위 제목)
    name: str = ""                                                 # 저장 파일 이름(문서 안에서 겹치지 않게 정함)

    @property
    def token(self) -> str:
        return f"[[FIG:{self.page_no}:{self.index}]]"

    @property
    def file_name(self) -> str:
        return self.name or f"p{self.page_no}_{self.index}.png"

    def contains(self, x: float, y: float) -> bool:
        x0, y0, x1, y1 = self.rect
        return x0 <= x <= x1 and y0 <= y <= y1


def _area(r) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _overlap(a, b) -> float:
    """두 사각형이 겹친 넓이 / 작은 쪽 넓이."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return (w * h) / max(1e-6, min(_area(a), _area(b)))


def _union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def find_figures(page: Any, page_no: int, regions: list[lr.Region]) -> list[Figure]:
    """영역 분류의 그림 영역과 PDF 에 든 큰 그림 파일을 합쳐 그림·도해 후보를 만든다."""
    pr = page.rect
    page_area = pr.width * pr.height
    if page_area <= 0:
        return []

    def ok(r) -> bool:
        return _MIN_AREA <= _area(r) / page_area < _MAX_AREA

    raster = []
    try:
        for img in page.get_images():
            for r in page.get_image_rects(img[0]):
                rect = (max(r.x0, pr.x0), max(r.y0, pr.y0), min(r.x1, pr.x1), min(r.y1, pr.y1))
                if ok(rect):
                    raster.append(rect)
    except Exception:
        pass

    rects = [r.rect for r in regions if r.kind in lr.FIGURE_KINDS and ok(r.rect)] + raster
    merged: list[tuple] = []
    for r in sorted(rects, key=lambda x: (x[1], x[0])):
        for i, m in enumerate(merged):
            if _overlap(r, m) >= 0.5:
                u = _union(r, m)
                # 합친 영역이 쪽 전체에 가까우면(영역 분류가 쪽을 통째로 그림으로 본 경우) 작은 쪽을 남긴다
                merged[i] = u if ok(u) else min(r, m, key=_area)
                break
        else:
            merged.append(r)

    tables = [r.rect for r in regions if r.kind in lr.TABLE_KINDS]
    figs = []
    for i, rect in enumerate(sorted(merged, key=lambda x: (x[1], x[0])), start=1):
        figs.append(Figure(
            page_no=page_no, index=i, rect=rect,
            is_raster=any(_overlap(rect, rr) >= 0.5 and _area(rr) >= _area(rect) * 0.5 for rr in raster),
            has_table=any(_overlap(rect, t) >= 0.5 for t in tables),
        ))
    return figs


_CAPTION_RE = re.compile(r"^\s*(?:【\s*)?(?:\[|<|〈)?\s*(?:그림|표|도표|사진|Figure|Fig\.?)\s*[\d\-.]*")
_CAPTION_ABOVE = 60     # 그림 위 이만큼(pt) 안의 제목 줄
_CAPTION_BELOW = 40     # 그림 아래 이만큼(pt) 안의 제목 줄
_CAPTION_MAX = 50


def is_caption_text(text: str) -> bool:
    return bool(_CAPTION_RE.match(text))


def pick_caption(rect: tuple, cands: list[tuple]) -> str:
    """그림 제목 고르기. cands: (y0, y1, x0, x1, 글자, 제목인가) — 같은 쪽 본문 블록.

    1) 그림 바로 위·아래의 '그림·표' 제목 줄  2) 그림 위쪽에서 가장 가까운 장·절 제목.
    """
    x0, y0, x1, y1 = rect

    def h_overlap(c) -> bool:
        return min(x1, c[3]) - max(x0, c[2]) > 0

    near = [c for c in cands if is_caption_text(c[4]) and h_overlap(c)
            and (0 <= y0 - c[1] <= _CAPTION_ABOVE or 0 <= c[0] - y1 <= _CAPTION_BELOW)]
    if near:
        best = min(near, key=lambda c: min(abs(y0 - c[1]), abs(c[0] - y1)))
        return _clean_caption(best[4])
    above = [c for c in cands if c[5] and c[1] <= y0 + 5]
    if above:
        return _clean_caption(max(above, key=lambda c: c[1])[4])
    return ""


def _clean_caption(t: str) -> str:
    t = " ".join(t.lstrip("#").split())
    t = re.sub(r"^【\s*(.*?)\s*】\s*", r"\1 ", t).strip()
    return t[:_CAPTION_MAX]


def file_stem(caption: str, max_len: int = 24) -> str:
    """파일 이름에 쓸 제목 — 한글·영문·숫자만 남기고 '_' 로 잇는다."""
    return re.sub(r"[^가-힣A-Za-z0-9]+", "_", caption).strip("_")[:max_len].strip("_")


def assign_names(figs: list[Figure]) -> None:
    """저장 파일 이름: p146_사전송금_흐름도.png. 제목이 없거나 이름이 겹치면 순번을 붙인다."""
    used: set[str] = set()
    for f in figs:
        stem = file_stem(f.caption)
        name = f"p{f.page_no}_{stem}.png" if stem else f"p{f.page_no}_{f.index}.png"
        if name in used:
            name = f"p{f.page_no}_{f.index}_{stem}.png" if stem else f"p{f.page_no}_{f.index}.png"
        used.add(name)
        f.name = name


def render_png(page: Any, fig: Figure) -> bytes:
    import fitz
    return page.get_pixmap(clip=fitz.Rect(*fig.rect), dpi=_RENDER_DPI, alpha=False).tobytes("png")


def linear_flow(words: list[tuple]) -> list[str]:
    """'STEP 1 … STEP n' 표지가 있는 일렬 흐름 → 단계 순서대로 내용 목록. 아니면 빈 목록.

    words: PyMuPDF get_text("words") 항목 (x0, y0, x1, y1, 낱말, …).
    표지가 가로로 놓였으면 x, 세로로 놓였으면 y 가 가장 가까운 표지에 나머지 낱말을 붙인다.
    """
    labels = []           # (단계 번호, cx, cy)
    used = set()
    ws = sorted(words, key=lambda w: (round(w[1]), w[0]))
    for i, w in enumerate(ws):
        text = w[4]
        m = re.fullmatch(r"(?:STEP|Step|step|단계)\.?(\d{1,2})", text)
        if m:
            labels.append((int(m.group(1)), (w[0] + w[2]) / 2, (w[1] + w[3]) / 2))
            used.add(i)
        elif _STEP_RE.match(text) and i + 1 < len(ws) and re.fullmatch(r"\d{1,2}", ws[i + 1][4]):
            nxt = ws[i + 1]
            labels.append((int(nxt[4]), (w[0] + nxt[2]) / 2, (w[1] + nxt[3]) / 2))
            used.update((i, i + 1))
    nums = sorted(n for n, _, _ in labels)
    if len(labels) < 2 or nums != list(range(1, len(labels) + 1)):
        return []

    xs = [cx for _, cx, _ in labels]
    ys = [cy for _, _, cy in labels]
    horizontal = (max(xs) - min(xs)) >= (max(ys) - min(ys))
    buckets: dict[int, list[tuple]] = {n: [] for n, _, _ in labels}
    for i, w in enumerate(ws):
        if i in used:
            continue
        cx, cy = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        n = min(labels, key=lambda lb: abs((lb[1] - cx) if horizontal else (lb[2] - cy)))[0]
        buckets[n].append(w)
    out = []
    for n in sorted(buckets):
        text = " ".join(w[4] for w in sorted(buckets[n], key=lambda w: (round(w[1]), w[0])))
        if not text:
            return []
        out.append(text)
    return out


def classify(fig: Figure) -> str:
    """양식 / 흐름도 / 도표 / 장식."""
    texts = [t for t, _ in fig.items if t.strip()]
    layer_chars = sum(len(re.sub(r"\s", "", t)) for t in texts)
    ocr_chars = len(re.sub(r"\s", "", fig.ocr_text))
    chars = max(layer_chars, ocr_chars)
    if len(texts) <= _DECOR_MAX_ITEMS and chars < _DECOR_MAX_CHARS:
        return KIND_DECOR
    if fig.flow:
        return KIND_FLOW
    joined = " ".join(texts) + " " + fig.ocr_text
    if _ARROW_RE.search(joined):
        return KIND_FLOW
    if fig.is_raster and (ocr_chars >= _FORM_MIN_OCR_CHARS or fig.has_table):
        return KIND_FORM
    if not fig.is_raster and layer_chars < ocr_chars:
        return KIND_CHART           # 글자를 선으로 그린 도표(글자 레이어 없음, OCR 로만 읽힘)
    if not fig.is_raster and len(texts) >= _FLOW_MIN_ITEMS:
        short = sorted(len(t) for t in texts)[len(texts) // 2] <= _FLOW_MAX_ITEM_CHARS
        if short:
            return KIND_FLOW
    if fig.has_table:
        return KIND_FORM
    return KIND_CHART


def render_block(fig: Figure) -> str:
    """도해 블록 Markdown. 장식이면 영역 안 글자만 본문 줄로 돌려준다(그림은 저장하지 않는다)."""
    texts = [" ".join(t.split()) for t, _ in fig.items if t.strip()]
    if fig.kind == KIND_DECOR:
        return "\n\n".join(texts)
    lines = [f"> [도해 p.{fig.page_no} — {fig.kind}]" + (f" {fig.caption}" if fig.caption else "")]
    if fig.flow:
        lines.append("> 순서: " + " → ".join(f"{i}. {t}" for i, t in enumerate(fig.flow, start=1)))
    elif texts:
        lines.append("> 글자: " + " / ".join(texts))
    if fig.ocr_text.strip() and len(re.sub(r"\s", "", fig.ocr_text)) > sum(len(re.sub(r"\s", "", t)) for t in texts):
        ocr = " / ".join(ln.strip() for ln in fig.ocr_text.splitlines() if ln.strip())
        lines.append("> 글자(OCR·참고용): " + ocr)
    alt = (fig.caption or f"p{fig.page_no}-{fig.index}").replace("[", "(").replace("]", ")")
    lines.append(f"> ![{alt}](<{IMG_DIR_TOKEN}/{fig.file_name}>)")
    return "\n".join(lines)


def summarize(figs: list[Figure]) -> str:
    """검토 사항에 적을 한 줄 — 종류별 건수와 쪽."""
    kept = [f for f in figs if f.kind != KIND_DECOR]
    if not kept:
        return ""
    parts = []
    for kind in (KIND_FORM, KIND_FLOW, KIND_CHART):
        pages = sorted({f.page_no for f in kept if f.kind == kind})
        if pages:
            n = sum(1 for f in kept if f.kind == kind)
            parts.append(f"{kind} {n}건(p.{', '.join(map(str, pages))})")
    return "그림·도해 " + ", ".join(parts)

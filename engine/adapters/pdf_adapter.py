# -*- coding: utf-8 -*-
"""adapters/pdf_adapter.py - PDF 문서 변환 어댑터.

- PyMuPDF (fitz) 기반 스마트 레이아웃 분석:
  * 수평 밴드(Horizontal Band) 및 다단(2단/3단 Column) 자동 감지/정렬
  * 머리글/바닥글/워터마크 노이즈 제거 (DBR, 잡지, 학술논문 등)
  * 표(find_tables) 추출 및 메모장 스타일 서식 평탄화
  * 불필요한 줄바꿈 제거 및 자연스러운 단락 복원
- 암호 걸린 PDF (doc.needs_pass) 감지 및 예외 처리
- 텍스트 레이어가 없는 스캔 PDF 인 경우 고해상도 렌더링 후 OCR 자동 수행 (Fallback)
"""
from __future__ import annotations

import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from adapters.base import BaseAdapter, ConversionResult, ScannedDocumentSkipped
from adapters.ocr_adapter import OcrAdapter
from core import figure_blocks as fb
from core import layout_regions as lr
from core import noise_rules, toc_headings
from core.pdf_headings import (apply_toc_headings, block_font_sizes, clean_toc_entries, printed_page_offset,
                               section_table, body_font_size, heading_level,
                               is_repeated_margin_block, repeated_margin_lines, strip_repeated_lines)
from core.text_cleaner import rows_to_table, tidy
from core.text_postprocessor import join_pages_with_marks, postprocess_markdown
from core.korean_spacing_corrector import refine_korean_text

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def is_header_footer_noise(text: str, y0: float, y1: float, page_h: float) -> bool:
    """잡지/논문 머리글, 바닥글, 다운로드 워터마크 노이즈 여부 판정."""
    t = text.strip()
    if not t:
        return True

    # 1. 다운로드 워터마크 (위치 무관)
    if "Downloaded by" in t or "(PREMIUM)" in t:
        return True

    # 2. 극단적인 상단 머리글 (y0 < 55)
    if y0 < 55:
        if len(t) < 80 and (
            any(kw in t for kw in ["Dong-A Business Review", "Special Report", "DBR", "www.dongabiz.com"])
            or re.match(r"^\d{1,4}(\s+.*)?$", t)
            or len(t) <= 4
        ):
            return True

    # 3. 극단적인 하단 바닥글 (y1 > page_h - 115, 즉 A4 기준 약 725 이상)
    if y1 > (page_h - 115):
        if len(t) < 80 and (
            any(kw in t for kw in ["Dong-A Business Review", "DBR", "www.dongabiz.com"])
            or re.match(r"^\d{1,4}$", t)
            or "No." in t
        ):
            return True

    return False


# 블록 잇기 기준 — 앞 블록의 마지막 줄이 단에서 흔한 줄 길이(중앙값)의 이만큼 이상 찼을 때만 다음 블록과 잇는다.
# 실측(2026-10-10, 결과_MD 표본 25권): 세로 간격만 보고 이어 붙여 짧은 줄로 끝나는 색인·차례 항목, 표 칸,
# 그림 라벨, 도서 광고('양장/12.000원'), 제목('Lead the Field')이 다음 본문에 붙었다. MyOCR text_refiner 와 같은 비율
_FULL_LINE_RATIO = 0.75
# 단어 첫머리에 올 수 없는 어미·조사 — 다음 블록이 이걸로 시작하면 앞 줄이 짧아도 한 단어가 잘린 것이라 잇는다
# (좁은 단: '…우월적 지위' ⟨블록 경계⟩ '를 확보했다'). '이·가·서·만·도' 는 독립 단어로도 쓰여 제외
_BOUND_START = {"며", "으며", "니", "으니", "니까", "지만", "면서", "도록", "거나", "는데", "은데", "으면",
                "는", "은", "을", "를", "에", "의", "에서", "에게", "으로", "로", "께서",
                "었다", "았다", "였다", "했다", "한다", "된다", "합니다", "입니다", "습니다", "니다"}


# 색인 항목: 낱말 뒤에 쪽번호(들)로 끝나는 줄 — 'teams, 141, 157-158'·'프레더릭 테일러 518, 627'
_INDEX_ENTRY_RE = re.compile(r"[가-힣A-Za-z)]\s*,?\s+\d{1,4}(?:[-–~]\d{1,4})?(?:\s*,\s*\d{1,4}(?:[-–~]\d{1,4})?)*\s*$")


def cover_title_hint(page: Any, max_chars: int = 80) -> str:
    """표지 쪽에서 가장 큰 글자로 적힌 줄들을 위에서 아래로 이어 제목 후보로 돌려준다.

    본문 첫 줄은 자료번호·누리집 주소인 경우가 많아(14건 중 5건) 제목으로 쓰기 어렵다.
    """
    lines = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            text = "".join(s["text"] for s in line["spans"]).strip()
            if len(text) >= 2:
                lines.append((max(s["size"] for s in line["spans"]), line["bbox"][1], text))
    if not lines:
        return ""
    biggest = max(size for size, _, _ in lines)
    big = sorted((y, text) for size, y, text in lines if size >= biggest * 0.6)
    return re.sub(r"\s+", " ", " ".join(text for _, text in big)).strip()[:max_chars]


def _starts_bound(text: str) -> bool:
    m = re.match(r"[가-힣]+", text.strip())
    return bool(m) and m.group(0) in _BOUND_START


def group_column_blocks_into_paragraphs(col_blocks: list[dict]) -> list[str]:
    """컬럼 내 연속된 줄(Line) 블록들을 자연스러운 단락(Paragraph)으로 병합."""
    if not col_blocks:
        return []

    lens = sorted(len(l.strip()) for b in col_blocks if not b.get("is_table")
                  for l in b["text"].splitlines() if l.strip())
    full = lens[len(lens) // 2] * _FULL_LINE_RATIO if lens else 0

    paragraphs = []
    curr_lines = []
    prev_b = None

    for b in col_blocks:
        # 표·도해 자리표시·장 절 제목은 앞뒤 문단과 잇지 않고 따로 둔다
        if b.get("is_table", False) or b["text"].startswith("#"):
            if curr_lines:
                paragraphs.append(" ".join(curr_lines))
                curr_lines = []
            paragraphs.append(b["text"])
            prev_b = None
            continue

        btext = b["text"].strip()
        if not btext:
            continue

        if prev_b is None:
            curr_lines.append(btext)
            prev_b = b
            continue

        y_gap = b["y0"] - prev_b["y1"]
        prev_text = prev_b["text"].strip()

        # 새 단락 시작 조건
        is_bullet = btext.startswith(("-", "•", "▶", "※", "*", "①", "②", "③", "1.", "2.", "3.", "4.", "5."))
        prev_ended = any(prev_text.endswith(ch) for ch in (".", "!", "?", "…", ":"))

        prev_last = prev_text.splitlines()[-1].strip()
        bound = re.search(r"[가-힣]$", prev_last) is not None and _starts_bound(btext)
        short_end = len(prev_last) < full and not bound   # 짧은 줄로 끝남 = 제목·항목·표 칸·라벨
        # 앞 문단이 끝났는데(마침표 등) 이 블록이 문장부호 없이 끝나는 짧은 한 줄 = 제목·항목 — 간격이 좁아도 떼어 둔다.
        # 앞 문단이 안 끝났으면 떼지 않는다: 문단 마지막 줄이 OCR 로 마침표를 잃은 경우('…사람들이 잘' ‖ '이해하지 못한다')
        short_label = (prev_ended and "\n" not in btext and len(btext) < full and not bound
                       and not any(btext.endswith(ch) for ch in (".", "!", "?", "…", ":", "”", "\"")))

        # 색인 항목끼리('teams, 141, 157-158' ‖ 'Ten Goal Exercise, 68, 180') — 단 전체가 짧아 길이로는 못 가른다
        index_pair = bool(_INDEX_ENTRY_RE.search(prev_last) and _INDEX_ENTRY_RE.search(btext.splitlines()[0]))

        if is_bullet or (prev_ended and y_gap > 8) or y_gap > 16 or short_end or short_label or index_pair:
            paragraphs.append(" ".join(curr_lines))
            curr_lines = [btext]
        elif bound:   # 끊긴 어미·조사 — 한 단어가 잘린 것이니 공백 없이 잇는다
            curr_lines[-1] = curr_lines[-1].rstrip() + btext
        else:
            curr_lines.append(btext)

        prev_b = b

    if curr_lines:
        paragraphs.append(" ".join(curr_lines))

    return paragraphs


def sort_band_blocks(blocks: list[dict], page_w: float) -> list[str]:
    """하나의 수평 밴드 내에서 텍스트 블록들을 올바른 독서 순서(다단 인식)로 정렬."""
    if not blocks:
        return []
    if len(blocks) == 1:
        return [blocks[0]["text"]]

    min_x = min(b["x0"] for b in blocks)
    max_x = max(b["x1"] for b in blocks)
    span_w = max_x - min_x

    # 너비가 밴드 전체 폭의 60% 이상인 전폭 블록 분리
    full_blocks = [b for b in blocks if b["w"] > span_w * 0.60]
    col_blocks = [b for b in blocks if b["w"] <= span_w * 0.60]

    # 거터(Gutter, 공백 구간) 찾기
    gutters = []
    if len(col_blocks) >= 2:
        hist_len = int(span_w) + 10
        coverage = [0] * hist_len
        for b in col_blocks:
            s = max(0, int(b["x0"] - min_x))
            e = min(hist_len, int(b["x1"] - min_x))
            for x in range(s, e):
                coverage[x] += 1

        start_x = int(span_w * 0.12)
        end_x = int(span_w * 0.88)
        in_gap = False
        gap_start = 0
        for x in range(start_x, end_x):
            if coverage[x] == 0:
                if not in_gap:
                    in_gap = True
                    gap_start = x
            else:
                if in_gap:
                    in_gap = False
                    if (x - gap_start) >= 6:  # 6pt 이상 공백이면 컬럼 거터로 판정
                        gutters.append(min_x + (gap_start + x) / 2.0)
        if in_gap and (end_x - gap_start) >= 6:
            gutters.append(min_x + (gap_start + end_x) / 2.0)

    # 거터가 없으면: 일반 Y축(위->아래) 정렬 후 단락 병합
    if not gutters:
        sorted_all = sorted(blocks, key=lambda b: (b["y0"], b["x0"]))
        return group_column_blocks_into_paragraphs(sorted_all)

    # 거터가 있으면: 다단 컬럼 분할
    num_cols = len(gutters) + 1
    cols = [[] for _ in range(num_cols)]

    for b in col_blocks:
        assigned = False
        for c_idx, g_x in enumerate(gutters):
            if b["cx"] < g_x:
                cols[c_idx].append(b)
                assigned = True
                break
        if not assigned:
            cols[-1].append(b)

    top_full = []
    bot_full = []
    if full_blocks:
        min_col_y = min((min(b["y0"] for b in c) for c in cols if c), default=0)
        for b in full_blocks:
            if b["y1"] <= min_col_y + 15:
                top_full.append(b)
            else:
                bot_full.append(b)
        top_full.sort(key=lambda b: b["y0"])
        bot_full.sort(key=lambda b: b["y0"])

    res = []
    for b in top_full:
        res.append(b["text"])

    for c in cols:
        c.sort(key=lambda b: b["y0"])
        col_paras = group_column_blocks_into_paragraphs(c)
        res.extend(col_paras)

    for b in bot_full:
        res.append(b["text"])

    return res


@dataclass
class DocContext:
    """문서 전체를 보고 정한 값 — 쪽마다 extract_pdf_page 에 넘긴다(intent 2026-12-01 1단계)."""
    body_size: float = 0.0                              # 본문 글자 크기
    repeated: set = field(default_factory=set)          # 반복 머리글·바닥글 줄
    use_layout: bool = True                             # 영역 분류(RapidLayout) 사용
    figures: list = field(default_factory=list)         # 찾은 그림·도해(Figure) — 쪽 추출이 채운다


_LOW_TEXT_CHARS = 50
_MARGIN_MAX_CHARS = 30
_OCR_IF_LAYER_CHARS_UNDER = 120


def _finish_figures(doc: Any, figures: list) -> list:
    """그림 파일이 대부분인 영역은 OCR 로 글자를 읽고, 종류를 정하고, 장식이 아니면 PNG 를 만든다."""
    # 글자 레이어가 거의 없는 영역(그림 파일, 글자를 선으로 그린 도표)은 OCR 로 읽는다
    raster = [f for f in figures
              if sum(len(re.sub(r"\s", "", t)) for t, _ in f.items) < _OCR_IF_LAYER_CHARS_UNDER]
    if raster:
        tmp_dir = Path(tempfile.mkdtemp(prefix="pdf_fig_"))
        try:
            paths = []
            for f in raster:
                p = tmp_dir / f"{f.page_no}_{f.index}.png"
                p.write_bytes(fb.render_png(doc[f.page_no - 1], f))
                paths.append(p)
            results = OcrAdapter().perform_ocr_batch(paths)
            for f, res in zip(raster, results or []):
                f.ocr_text = (res or {}).get("text", "") or ""
        except Exception:
            pass
        finally:
            import shutil
            shutil.rmtree(tmp_dir, ignore_errors=True)
    for f in figures:
        f.kind = fb.classify(f)
        if f.kind != fb.KIND_DECOR:
            f.png = fb.render_png(doc[f.page_no - 1], f)
    fb.assign_names([f for f in figures if f.kind != fb.KIND_DECOR])
    return figures


def _fill_figure_blocks(body: str, figures: list) -> str:
    by_token = {f.token: f for f in figures}

    def repl(m):
        f = by_token.get(m.group(0))
        return fb.render_block(f) if f else ""

    body = fb.PLACEHOLDER_RE.sub(repl, body)
    return re.sub(r"\n{3,}", "\n\n", body)


def _fill_undetected_cells(page: Any, tab: Any, grid: list) -> None:
    """find_tables 가 칸으로 못 잡은 자리(None)의 글자를 채운다 — 표 안 글자 블록은 본문에서 빠지므로
    그대로 두면 조용히 사라진다(05번 p61 전화번호 '042-714-7535').

    칸 자리 = 같은 열의 다른 칸 x 범위 × 같은 행의 다른 칸 y 범위. 병합된 칸이 이미 덮는 글자는 채우지 않는다.
    """
    rows = tab.rows
    cells = [c for r in rows for c in r.cells if c]
    words = page.get_text("words")
    for i, row in enumerate(rows):
        ys = [c for c in row.cells if c]
        if not ys or i >= len(grid):
            continue
        for j, c in enumerate(row.cells):
            if c is not None or j >= len(grid[i]):
                continue
            xs = [r.cells[j] for r in rows if j < len(r.cells) and r.cells[j]]
            if not xs:
                continue
            x0, x1, y0, y1 = xs[0][0], xs[0][2], ys[0][1], ys[0][3]
            got = [w[4] for w in words
                   if x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1
                   and not any(k[0] <= (w[0] + w[2]) / 2 <= k[2] and k[1] <= (w[1] + w[3]) / 2 <= k[3] for k in cells)]
            if got:
                grid[i][j] = " ".join(got)


def _wrapped_header_spot(b: Any, page_h: float, sizes: dict, body_size: float) -> bool:
    """두 줄로 접힌 머리글이 놓일 자리인가 — 쪽 위 12% 안에서 시작하거나 아래 12% 안에서 끝나고(01번 p20: 0.088~0.121),
    글자가 본문보다 크지 않다. 장 표지 제목(03번 p16: 0.075~0.175, 24.8pt)은 머리글과 글자가 같아도 남긴다."""
    if not (b[1] <= page_h * 0.12 or b[3] >= page_h * 0.88):
        return False
    return sizes.get(b[5], 0.0) <= body_size * 1.2


def _in_any(rects, x: float, y: float) -> bool:
    return any(r[0] <= x <= r[2] and r[1] <= y <= r[3] for r in rects)


def extract_pdf_page(page: Any, ctx: DocContext | None = None) -> str:
    """PDF 한 페이지에서 표와 다단 텍스트를 최적의 독서 순서로 추출.

    ctx 가 있으면 영역 분류로 머리글·바닥글·쪽 옆 탭을 빼고, 장·절 제목에 '###' 를 붙이고,
    그림·도해 영역 글자를 본문 흐름에서 빼 도해 블록 자리표시([[FIG:쪽:순번]])로 둔다.
    """
    page_w = page.rect.width
    page_h = page.rect.height
    page_no = page.number + 1

    regions = lr.detect(page) if (ctx and ctx.use_layout) else []
    margin_rects = [r.rect for r in regions if r.kind in lr.MARGIN_KINDS]
    title_regions = [r for r in regions if r.kind in lr.TITLE_KINDS]
    figs = fb.find_figures(page, page_no, regions) if ctx is not None else []
    sizes = block_font_sizes(page) if ctx is not None else {}
    caps: list[tuple] = []          # 그림 제목 후보 (y0, y1, x0, x1, 글자, 제목인가)

    tab_rects = []
    page_elements = []
    # 글자 대응표가 깨진 글꼴(DBR 표·제목 등)의 줄은 이미지로 다시 읽어 고친다 — 표 칸·본문 블록 모두
    from core.garbled_font import page_fixer
    fix, _ = page_fixer(page)

    # 1. 표(find_tables) 감지 및 메모장 서식 평탄화
    try:
        tabs = page.find_tables()
        for tab in tabs:
            # 흐름도·양식 그림 영역 안에서 잡힌 '표'는 도형 칸을 표로 잘못 본 것 — 도해 블록이 맡는다
            tcx, tcy = (tab.bbox[0] + tab.bbox[2]) / 2, (tab.bbox[1] + tab.bbox[3]) / 2
            # 표 자리를 막지 않는다 — 그림 안 글자는 도해 블록으로, 그림 밖 글자는 본문으로 간다
            if any(f.contains(tcx, tcy) for f in figs):
                continue
            tab_rects.append(tab.bbox)
            grid = tab.extract()
            if grid:
                _fill_undetected_cells(page, tab, grid)
                grid = [[fix(c) if isinstance(c, str) else c for c in row] for row in grid]
                # 장식 격자를 표로 잡은 것 — 칸 글자가 반복 머리글뿐이면 버린다(01번 p10·66·100)
                cells = "\n".join(c for row in grid for c in row if isinstance(c, str) and c.strip())
                if ctx is not None:
                    inside = [b for b in page.get_text("blocks") if b[4].strip()
                              and tab.bbox[0] <= (b[0] + b[2]) / 2 <= tab.bbox[2]
                              and tab.bbox[1] <= (b[1] + b[3]) / 2 <= tab.bbox[3]]
                    at_margin = bool(inside) and all(
                        _wrapped_header_spot(b, page_h, sizes, ctx.body_size) for b in inside)
                    if is_repeated_margin_block(cells, ctx.repeated, at_margin):
                        continue
                t_str = rows_to_table(grid)
                if t_str:
                    bx0, by0, bx1, by1 = tab.bbox
                    page_elements.append({
                        "x0": bx0,
                        "y0": by0,
                        "x1": bx1,
                        "y1": by1,
                        "cx": (bx0 + bx1) / 2.0,
                        "cy": (by0 + by1) / 2.0,
                        "w": bx1 - bx0,
                        "h": by1 - by0,
                        "text": t_str,
                        "is_table": True,
                    })
    except Exception:
        tab_rects = []

    # 2. 일반 텍스트 블록 수집
    raw_blocks = page.get_text("blocks")
    for b in raw_blocks:
        if len(b) >= 7 and b[6] == 1:
            continue  # 이미지 제외
        bx0, by0, bx1, by1, btext = b[0], b[1], b[2], b[3], fix(b[4]).strip()
        if not btext:
            continue
        if is_header_footer_noise(btext, by0, by1, page_h):
            continue

        bcx = (bx0 + bx1) / 2.0
        bcy = (by0 + by1) / 2.0

        # 그림·도해 영역 안 글자 — 본문 흐름에서 빼 도해 블록으로 모은다 (표 판정보다 먼저)
        fig = next((f for f in figs if f.contains(bcx, bcy)), None)
        if fig is not None:
            fig.items.append((btext, (bx0, by0, bx1, by1)))
            continue

        if ctx is not None:
            # 반복 머리글·바닥글, 영역 분류가 본 쪽 가장자리(머리글·쪽 번호·옆 탭)
            if is_repeated_margin_block(btext, ctx.repeated, _wrapped_header_spot(b, page_h, sizes, ctx.body_size)):
                continue
            if by1 <= page_h * 0.12 or by0 >= page_h * 0.88:
                btext = strip_repeated_lines(btext, ctx.repeated)
                if not btext:
                    continue
            # 영역 분류가 가장자리 글자로 본 블록이라도 실제로 쪽 가장자리에 있을 때만 뺀다
            # (04 p9: 양식 옆 본문 글자를 aside_text 로 봐서 주소·담당자가 사라졌다)
            at_edge = (by1 <= page_h * 0.12 or by0 >= page_h * 0.88
                       or bx1 <= page_w * 0.12 or bx0 >= page_w * 0.88)
            # 길게 적힌 가장자리 글(면책 문구 등, 09번)은 본문으로 남긴다 — 짧은 머리글·쪽 번호만 뺀다
            if at_edge and _in_any(margin_rects, bcx, bcy) and len(btext) <= _MARGIN_MAX_CHARS:
                continue

        # 표 영역과 겹치는지 체크 (중심점 기준)
        in_tab = False
        for tr in tab_rects:
            if tr[0] - 5 <= bcx <= tr[2] + 5 and tr[1] - 5 <= bcy <= tr[3] + 5:
                in_tab = True
                break
        if in_tab:
            continue

        if ctx is not None:
            level = heading_level(
                btext, sizes.get(b[5], 0.0), ctx.body_size,
                in_title_region=any(r.contains(bcx, bcy) for r in title_regions),
                is_doc_title=any(r.kind == "doc_title" and r.contains(bcx, bcy) for r in title_regions),
            )
            if level:
                btext = "#" * level + " " + " ".join(btext.split())
            in_fig_title = any(r.kind == "figure_title" and r.contains(bcx, bcy) for r in regions)
            caps.append((by0, by1, bx0, bx1, btext.lstrip("#").strip(),
                         bool(level) or in_fig_title or fb.is_caption_text(btext)))

        page_elements.append({
            "x0": bx0,
            "y0": by0,
            "x1": bx1,
            "y1": by1,
            "cx": bcx,
            "cy": bcy,
            "w": bx1 - bx0,
            "h": by1 - by0,
            "text": btext,
            "is_table": False,
        })

    # 그림·도해 — 영역 자리에 자리표시를 둔다(독서 순서는 다른 블록과 같이 정해진다)
    for fig in figs:
        if ctx is not None:
            fig.words = [w for w in page.get_text("words") if fig.contains((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)]
            fig.flow = fb.linear_flow(fig.words)
            fig.caption = fb.pick_caption(fig.rect, caps)
            ctx.figures.append(fig)
        x0, y0, x1, y1 = fig.rect
        page_elements.append({
            "x0": x0, "y0": y0, "x1": x1, "y1": y1,
            "cx": (x0 + x1) / 2.0, "cy": (y0 + y1) / 2.0,
            "w": x1 - x0, "h": y1 - y0,
            "text": fig.token,
            "is_table": True,       # 문단 잇기에서 따로 떼어 두는 덩어리로 다룬다
        })

    if not page_elements:
        return ""

    min_x = min(e["x0"] for e in page_elements)
    max_x = max(e["x1"] for e in page_elements)
    content_w = max_x - min_x

    # 3. 수평 밴드 분할 (전폭 블록 기준)
    cut_ys = []
    for e in page_elements:
        if e["w"] > content_w * 0.55:
            cut_ys.append(e["y0"] - 2)
            cut_ys.append(e["y1"] + 2)

    cut_ys = sorted(list(set(cut_ys)))
    cleaned_cuts = []
    for cy in cut_ys:
        if cy <= 60 or cy >= (page_h - 120):
            continue
        if not cleaned_cuts or (cy - cleaned_cuts[-1]) >= 20:
            cleaned_cuts.append(cy)

    bands = []
    prev_y = 0.0
    for cy in cleaned_cuts:
        band_b = [e for e in page_elements if prev_y <= e["cy"] < cy]
        if band_b:
            bands.append(band_b)
        prev_y = cy
    last_band = [e for e in page_elements if e["cy"] >= prev_y]
    if last_band:
        bands.append(last_band)

    # 4. 각 밴드별 다단 정렬 및 결합
    all_texts = []
    for band in bands:
        all_texts.extend(sort_band_blocks(band, page_w))

    return "\n\n".join(all_texts)


def reconstruct_ocr_page(lines: list[dict], img_w: float, img_h: float) -> str:
    """OCR 인식 라인들과 바운딩 박스를 분석하여 스캔 도서 레이아웃을 고품질 단락으로 재구성."""
    from core.text_postprocessor import (
        clean_ocr_artifacts,
        fix_english_confusion,
        fix_hyphenated_words,
        fix_punctuation_spacing,
        join_split_particles,
        normalize_unicode_and_invisible,
        remove_noise_lines,
        strip_scan_margin_noise,
    )

    if not lines:
        return ""

    valid_lines = []
    for l in lines:
        txt = l.get("text", "").strip()
        if not txt:
            continue
        box = l.get("box", [0, 0, 0, 0])
        # 스캔 마진 잡음 1차 정제
        txt_clean = strip_scan_margin_noise(txt)
        if not txt_clean:
            continue
        meaningful = re.sub(r"[^\w가-힣]", "", txt_clean)
        if len(meaningful) < 1:
            continue

        # 상단/하단 여백(상위 12%, 하위 10%)의 러닝헤더/러닝푸터 및 쪽번호 필터링
        y0, y1 = box[1], box[3]
        if y0 < img_h * 0.12 or y1 > img_h * 0.90:
            # 1. 단독 쪽번호나 짧은 기호
            if txt_clean.isdigit() or len(meaningful) <= 2:
                continue
            # 2. "20 분석의 힘" 또는 "PART 1 ... 19" 같은 러닝헤더/푸터 패턴
            if re.search(r"^\d{1,4}\s+[\w가-힣\s]{2,20}$", txt_clean) or re.search(r"^[\w가-힣\s]{2,30}\s*\d{1,4}$", txt_clean):
                continue

        valid_lines.append({
            "text": txt_clean,
            "score": l.get("score", 0.0),
            "box": box,
            "x0": box[0], "y0": box[1], "x1": box[2], "y1": box[3],
            "cx": (box[0] + box[2]) / 2.0,
            "cy": (box[1] + box[3]) / 2.0,
            "w": box[2] - box[0],
            "h": box[3] - box[1],
        })

    if not valid_lines:
        return ""

    # Y좌표 기준 정렬
    valid_lines.sort(key=lambda item: (item["y0"], item["x0"]))

    # 같은 행에 있는 텍스트(예: 목차 제목과 우측 쪽번호) 가로 병합
    rows = []
    curr_row = []
    for item in valid_lines:
        if not curr_row:
            curr_row.append(item)
        else:
            avg_h = sum(x["h"] for x in curr_row) / len(curr_row)
            if abs(item["cy"] - curr_row[0]["cy"]) < max(12, avg_h * 0.5):
                curr_row.append(item)
            else:
                rows.append(curr_row)
                curr_row = [item]
    if curr_row:
        rows.append(curr_row)

    row_strings = []
    for row in rows:
        row.sort(key=lambda x: x["x0"])
        # 01_OCR noise_rules: 그림·장식을 읽은 잡음 줄은 버리고, 본문 줄은 잡음 토큰·전각 부호·깨진 번호만 고친다
        # (단락으로 묶기 전에 해야 잡음 줄이 본문 단락에 섞이지 않는다)
        row_text = noise_rules.clean_page(" ".join(x["text"] for x in row))
        if not row_text:
            continue
        row_strings.append({
            "text": row_text,
            "y0": min(x["y0"] for x in row),
            "y1": max(x["y1"] for x in row),
            "h": max(x["h"] for x in row),
        })

    # 줄 간격(y-gap) 분석을 통한 단락 그룹화
    paragraphs = []
    curr_p = []
    prev_row = None

    for r in row_strings:
        rtxt = r["text"].strip()
        if not rtxt:
            continue

        if prev_row is None:
            curr_p.append(rtxt)
            prev_row = r
            continue

        y_gap = r["y0"] - prev_row["y1"]
        prev_txt = prev_row["text"].strip()

        # 새 단락 시작 판별
        is_heading = bool(re.match(r"^(?:PART|CHAPTER|SECTION|제\s*\d+\s*[장절편]|부록|감사의\s*글|\d+[.．]\s|\||\[|\#)", rtxt, re.IGNORECASE))
        prev_is_short = len(prev_txt) < 14 and not any(prev_txt.endswith(ch) for ch in (",", "와", "과", "및", "등"))
        prev_ended = any(prev_txt.endswith(ch) for ch in (".", "!", "?", "…", ":", ";"))

        if is_heading or prev_is_short or (prev_ended and y_gap > r["h"] * 0.6) or (y_gap > r["h"] * 1.5):
            paragraphs.append(" ".join(curr_p))
            curr_p = [rtxt]
        else:
            curr_p.append(rtxt)

        prev_row = r

    if curr_p:
        paragraphs.append(" ".join(curr_p))

    raw_page_text = "\n\n".join(paragraphs)
    # 정제 규칙 파이프라인
    cleaned_page = normalize_unicode_and_invisible(raw_page_text)
    cleaned_page = fix_english_confusion(cleaned_page)
    cleaned_page = fix_hyphenated_words(cleaned_page)
    cleaned_page = clean_ocr_artifacts(cleaned_page)
    cleaned_page = remove_noise_lines(cleaned_page)
    cleaned_page = join_split_particles(cleaned_page)
    cleaned_page = refine_korean_text(cleaned_page)
    cleaned_page = fix_punctuation_spacing(cleaned_page)

    return cleaned_page


def apply_ocr_page_rules(pages: list[str]) -> list[str]:
    """OCR 쪽 목록 단위 규칙(01_OCR noise_rules): 쪽마다 다르게 깨져 읽힌 머리글 제거,
    출처 표기 명언집의 '명언 → 저자' 그룹 경계 표지. 디지털 문서 경로에는 쓰지 않는다."""
    pages, _ = noise_rules.strip_fuzzy_headers(pages)
    pages, _ = noise_rules.group_attributed_quotes(pages)
    return pages


def apply_ocr_text_rules(text: str) -> str:
    """OCR 본문 단위 규칙(01_OCR noise_rules) — 줄 잇기(postprocess_markdown)가 끝난 뒤에 부른다."""
    text = noise_rules.finish_groups(text)              # 그룹 경계 표지 → 빈 줄
    text, _ = noise_rules.repair_quote_brackets(text)   # 인용 괄호 〈〉「」『』 짝 복원
    text, _ = noise_rules.split_language_lines(text)    # 한 줄에 붙은 한글·영어 문장 가르기
    if noise_rules.is_numbered_book(text):              # 번호 붙은 항목 책(명언집)만 — 일반 표·목록 보호
        text, _ = noise_rules.redistribute_number_stacks(text)
        text, _ = noise_rules.paragraph_entries(text)
    return text


class PdfAdapter(BaseAdapter):
    """PDF 문서 변환기."""

    def can_handle(self, ext: str) -> bool:
        return ext.lower() == ".pdf"

    def convert(self, path: Path, session: Any = None, skip_scanned: bool = False, **kwargs) -> ConversionResult:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz

        abs_path = str(path.resolve())
        doc = fitz.open(abs_path)

        if doc.needs_pass:
            doc.close()
            raise RuntimeError("password_protected: 암호가 걸린 PDF 문서입니다.")

        pages_extracted = []
        total_chars = 0
        layer_chars = sum(len(p.get_text().strip()) for p in doc)
        is_scan_doc = (layer_chars / max(1, len(doc))) < 20
        ctx = None
        if not is_scan_doc:
            ctx = DocContext(body_size=body_font_size(doc), repeated=repeated_margin_lines(doc),
                             use_layout=lr.is_available())

        try:
            for p_num, page in enumerate(doc, start=1):
                p_text = extract_pdf_page(page, ctx)
                total_chars += len(p_text)
                pages_extracted.append((p_num, p_text))

            page_count = len(doc)
            title_hint = cover_title_hint(doc[0]) if page_count else ""
            # 페이지당 평균 글자 수가 20자 미만이면 스캔 PDF로 간주하고 OCR 수행
            is_scan = (total_chars / max(1, page_count)) < 20

            if is_scan and skip_scanned:
                raise ScannedDocumentSkipped(
                    f"텍스트 레이어가 없는 스캔 PDF (글자 수: {total_chars}자, {page_count}페이지) - 변환 제외"
                )

            if not is_scan and total_chars > 0:
                # 텍스트 레이어 정상 추출 완료: 쪽 표시(<!-- p.N -->)를 넣어 잇는다.
                # 쪽 경계에서 이어지는 문단은 끊지 않고 표시를 그 문단 앞에 둔다
                book_offset = printed_page_offset(doc)          # 책 쪽 − PDF 쪽 (같거나 규칙이 없으면 None)
                body = join_pages_with_marks(pages_extracted, offset=book_offset)
                final_body = postprocess_markdown(tidy(body))

                # 그림·도해: 분류하고 자리표시를 도해 블록으로 바꾼다(정제가 끝난 뒤에 넣어 블록 글자를 보존)
                figures = _finish_figures(doc, ctx.figures if ctx else [])
                final_body = _fill_figure_blocks(final_body, figures)
                # 글자 크기로 못 잡은 장·절 제목을 차례 항목과 대조해 보완한다
                toc_entries, toc_pages = toc_headings.extract_toc_text([p.get_text() for p in doc])
                toc_entries = clean_toc_entries(toc_entries, title_hint)
                final_body, _ = apply_toc_headings(final_body, toc_entries, toc_pages)
                # 본문 앞에 장·절 목차 표(쪽 범위) — 필요한 절만 골라 읽게
                table = section_table(final_body, book_offset, skip_pages=toc_pages)
                if table:
                    final_body = table + "\n\n" + final_body

                low_pages = [n for n, p in enumerate(doc, start=1) if len(p.get_text().strip()) < _LOW_TEXT_CHARS]
                kept = [f for f in figures if f.kind != fb.KIND_DECOR]
                notes = []
                if kept:
                    notes.append(fb.summarize(figures) + " — 원본 그림과 대조 필요")
                if low_pages:
                    notes.append(f"글자 {_LOW_TEXT_CHARS}자 미만 쪽 {len(low_pages)}개(p.{', '.join(map(str, low_pages))})")
                if ctx and not ctx.use_layout:
                    notes.append("영역 분류(rapid-layout) 꺼짐 — 제목·그림 처리 일부 생략")

                return ConversionResult(
                    body=final_body,
                    tables="",
                    pages=pages_extracted,
                    title_hint=title_hint,
                    conversion_method="native",
                    ocr_required=False,
                    ocr_confidence="unknown",
                    review_required=bool(kept),
                    status="success",
                    unrecognized_areas="; ".join(notes) if notes else "없음",
                    structural_damage_risk="중간 — 그림·도해 내용은 블록과 그림 파일로 확인" if kept else "낮음",
                    action_items="도해 블록의 그림 파일을 원본과 대조" if kept else "없음",
                    extra_metadata={"figures": [{"page": f.page_no, "file": f.file_name, "png": f.png}
                                                for f in kept]},
                )

            # --- 스캔 PDF 처리: 고해상도 이미지 렌더링 후 OCR 실행 ---
            ocr_adapter = OcrAdapter()
            tmp_img_paths = []
            page_dims = []
            tmp_dir = Path(tempfile.mkdtemp(prefix="pdf_ocr_"))

            try:
                for p_num, page in enumerate(doc, start=1):
                    # 2.5배율 렌더링 (약 180 DPI)으로 한글 받침 및 세밀한 텍스트 인식률 향상
                    mat = fitz.Matrix(2.5, 2.5)
                    pix = page.get_pixmap(matrix=mat)
                    img_file = tmp_dir / f"page_{p_num:03d}.png"
                    pix.save(str(img_file))
                    tmp_img_paths.append(img_file)
                    page_dims.append((pix.width, pix.height))

                ocr_results = ocr_adapter.perform_ocr_batch(tmp_img_paths, lang="korean")

                page_texts = []
                avg_scores = []
                for res, (pw, ph) in zip(ocr_results, page_dims):
                    lines = res.get("lines", [])
                    if lines:
                        p_txt = reconstruct_ocr_page(lines, pw, ph)
                    else:
                        p_txt = noise_rules.clean_page(res.get("text", "").strip())
                    page_texts.append(p_txt.strip())
                    if "avg_score" in res:
                        avg_scores.append(res["avg_score"])
                # 문서 전체를 봐야 하는 규칙(깨진 머리글·명언 그룹)은 쪽을 잇기 전에
                page_texts = apply_ocr_page_rules(page_texts)

                ocr_pages = [(p_num, p_txt.strip()) for p_num, p_txt in enumerate(page_texts, start=1)]
                # D-13 규칙 기반 쪽 경계 단락 재결합 + 쪽 표시(<!-- p.N -->)
                ocr_body = join_pages_with_marks(ocr_pages, dehyphenate=True)
                final_ocr_body = apply_ocr_text_rules(postprocess_markdown(tidy(ocr_body)))

                mean_score = sum(avg_scores) / len(avg_scores) if avg_scores else 0.0
                conf = "high" if mean_score >= 0.85 else ("medium" if mean_score >= 0.65 else "low")
                if not avg_scores:
                    conf = "unknown"

                review_req = conf in ("low", "unknown") or mean_score < 0.7

                return ConversionResult(
                    body=final_ocr_body,
                    tables="",
                    pages=ocr_pages,
                    conversion_method="ocr",
                    ocr_required=True,
                    ocr_confidence=conf,
                    review_required=review_req,
                    status="partial" if review_req else "success",
                    unrecognized_areas="스캔 이미지 인식 저품질 페이지 확인 필요" if review_req else "없음",
                    action_items="OCR 결과 원본 대조 검토" if review_req else "없음",
                )
            finally:
                import shutil
                shutil.rmtree(tmp_dir, ignore_errors=True)

        finally:
            if hasattr(doc, "is_closed"):
                if not doc.is_closed:
                    doc.close()
            else:
                try:
                    doc.close()
                except Exception:
                    pass

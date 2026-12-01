"""PDF 장·절 제목 판별과 반복 머리글 찾기 (intent 2026-12-01 PDF변환품질개선 1단계 4·5번).

제목: 본문 글자 크기(문서에서 가장 많이 쓰인 크기)보다 큰 짧은 줄, 또는 영역 분류가 제목으로 본 줄.
변환기 틀이 '# 문서 제목' → '## 본문 내용' 이므로 본문 안 제목은 '###' 부터 쓴다.
반복 머리글: 쪽 위·아래 가장자리에 3쪽 이상 똑같이 되풀이되는 줄.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

# 제목 단계 — 본문 글자 크기 대비 비율
_LEVEL3_RATIO = 1.7     # 장 제목
_LEVEL4_RATIO = 1.25    # 절 제목
_MAX_HEADING_CHARS = 60
_MARGIN_ZONE = 0.12     # 쪽 위·아래 12%
_MIN_REPEAT_PAGES = 3

_SENTENCE_END_RE = re.compile(r"(?:다|요|음|함|임)[.]$|[.,;:]$")
# 글머리표로 시작하는 줄은 제목이 아니다 — '○ 의의' 의 ○ 는 PDF 에서 ◯·ㅇ·o 로도 나온다(14번)
_BULLET_START_RE = re.compile(r"^(?:[-•·※*▶▷◦▪■□●○◯◆◇☞→❍]|[ㅇoO0]\s)")
_NOT_TITLE_RE = re.compile(r"^[\d\s.,\-–~/()%]+$|^https?://|^www\.")


def norm_line(s: str) -> str:
    return re.sub(r"[^가-힣A-Za-z0-9]", "", s)


def _norm_repeat(s: str) -> str:
    """반복 줄 비교용 — 숫자도 뺀다('12 외국투자가를 위한 통관가이드'의 쪽 번호가 쪽마다 달라서)."""
    return re.sub(r"[^가-힣A-Za-z]", "", s)


def block_font_sizes(page: Any) -> dict[int, float]:
    """블록 번호 → 그 블록에서 가장 많은 글자가 쓴 글자 크기."""
    sizes: dict[int, float] = {}
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        count: Counter = Counter()
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                n = len(span.get("text", "").strip())
                if n:
                    count[round(span["size"], 1)] += n
        if count:
            sizes[block.get("number", -1)] = count.most_common(1)[0][0]
    return sizes


def body_font_size(doc: Any, max_pages: int = 60) -> float:
    """문서 본문 글자 크기 — 글자 수 기준으로 가장 많이 쓰인 크기. 쪽이 많으면 고르게 뽑아 본다."""
    n = len(doc)
    step = max(1, n // max_pages)
    count: Counter = Counter()
    for i in range(0, n, step):
        for block in doc[i].get_text("dict").get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    k = len(span.get("text", "").strip())
                    if k:
                        count[round(span["size"], 1)] += k
    return count.most_common(1)[0][0] if count else 0.0


def heading_level(text: str, size: float, body_size: float, in_title_region: bool = False,
                  is_doc_title: bool = False) -> int:
    """제목이면 Markdown 단계(3~5), 아니면 0."""
    t = " ".join(text.split())
    if not (2 <= len(t) <= _MAX_HEADING_CHARS) or text.count("\n") > 1:
        return 0
    if _NOT_TITLE_RE.search(t) or _BULLET_START_RE.match(t) or _SENTENCE_END_RE.search(t):
        return 0
    if not re.search(r"[가-힣A-Za-z]{2,}", t):
        return 0
    ratio = (size / body_size) if body_size else 1.0
    if is_doc_title or ratio >= _LEVEL3_RATIO:
        return 3
    if ratio >= _LEVEL4_RATIO:
        return 4
    return 5 if in_title_region else 0


def repeated_margin_lines(doc: Any) -> set[str]:
    """쪽 가장자리에서 3쪽 이상 똑같이 되풀이되는 줄(한글·영문만 남긴 꼴 — 쪽 번호가 붙어도 같은 줄)."""
    seen: Counter = Counter()
    for page in doc:
        h, w = page.rect.height, page.rect.width
        lines = set()
        for b in page.get_text("blocks"):
            if len(b) >= 7 and b[6] != 0:
                continue
            # 위·아래 머리글·바닥글, 왼쪽·오른쪽 가장자리 탭('PART 02. …')
            if (b[3] <= h * _MARGIN_ZONE or b[1] >= h * (1 - _MARGIN_ZONE)
                    or b[2] <= w * _MARGIN_ZONE or b[0] >= w * (1 - _MARGIN_ZONE)):
                for ln in b[4].splitlines():
                    n = _norm_repeat(ln)
                    if len(n) >= 4:
                        lines.add(n)
        seen.update(lines)
    return {ln for ln, c in seen.items() if c >= _MIN_REPEAT_PAGES}


def is_repeated_margin_block(text: str, repeated: set[str]) -> bool:
    """블록의 모든 줄이 반복 머리글이면 True."""
    lines = [_norm_repeat(ln) for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    return bool(lines) and all(ln in repeated for ln in lines)

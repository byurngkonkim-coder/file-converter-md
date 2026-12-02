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
# 조사로 끝나거나 조사로 시작하는 줄 = 문장 조각. '이·가·고·서·도' 는 '길라잡이·투자가' 같은 낱말 끝과 겹쳐 뺀다
_PARTICLE_END_RE = re.compile(r"(?:을|를|은|는|의|에|와|과|으로|등)$|^(?:으로|을|를|은|는|에|의|와|과)\s|^(?:CONTENTS|차례|목차)\b")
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
    # 강조용 큰 글씨 문장 조각(04번 '…사전 수출허가를', '…작성합니다. (관련서류…)')은 제목이 아니다
    if _PARTICLE_END_RE.search(t) or re.search(r"[다요]\.\s", t):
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


_PRINTED_NO_RE = re.compile(r"^(\d{1,4})$|^(\d{1,4})\s*[•·|ㅣ]\s|[•·|ㅣ]\s*(\d{1,4})$")
_MIN_OFFSET_SHARE = 0.5


def printed_page_offset(doc: Any) -> int | None:
    """책에 인쇄된 쪽 번호 − PDF 쪽 번호. 쪽 가장자리의 번호('10', '10 • 관세청')에서 가장 흔한 차이를 쓴다.

    절반 이상의 쪽에서 같은 차이가 나오고 그 차이가 0 이 아닐 때만 돌려준다(0 이면 책 쪽 = PDF 쪽).
    실측(2026-12-01): 04번 −2(85%), 14번 −2(96%). 펼침면 PDF(08번) 등 규칙이 없으면 None.
    """
    n = len(doc)
    if not n:
        return None
    offs: Counter = Counter()
    for i, page in enumerate(doc, start=1):
        h = page.rect.height
        found = None
        for b in page.get_text("blocks"):
            if b[3] <= h * _MARGIN_ZONE or b[1] >= h * (1 - _MARGIN_ZONE):
                for ln in b[4].splitlines():
                    m = _PRINTED_NO_RE.search(ln.strip())
                    if m:
                        found = int(next(g for g in m.groups() if g)) - i
                        break
            if found is not None:
                break
        if found is not None:
            offs[found] += 1
    if not offs:
        return None
    off, cnt = offs.most_common(1)[0]
    return off if off != 0 and cnt / n >= _MIN_OFFSET_SHARE else None


def section_table(body: str, offset: int | None = None, max_rows: int = 120,
                  skip_pages: list[int] | None = None) -> str:
    """본문 장·절 제목(###·####)과 쪽 범위로 '장·절 목차' 표를 만든다. 제목이 없으면 빈 문자열.

    쪽은 제목 앞의 가장 가까운 쪽 표시에서 읽는다. 끝 쪽 = 같거나 높은 단계의 다음 제목이 시작하는 쪽 − 1
    (다음 제목이 같은 쪽이면 시작 쪽). 행이 max_rows 를 넘으면 '###' 만 싣는다.
    """
    page = 0
    items = []          # (단계, 제목, 시작 쪽)
    last_page = 0
    for ln in body.split("\n"):
        m = _PAGE_MARK_LINE_RE.match(ln)
        if m:
            page = int(m.group(1))
            last_page = max(last_page, page)
            continue
        h = re.match(r"^(#{3,4}) (.+)$", ln)
        if h and page and page not in (skip_pages or ()):      # 차례 쪽의 제목은 싣지 않는다
            items.append((len(h.group(1)), h.group(2).strip(), page))
    if not items:
        return ""
    if len(items) > max_rows:
        items = [it for it in items if it[0] == 3][:max_rows]
        if not items:
            return ""
    rows = []
    for k, (level, title, start) in enumerate(items):
        nxt = next((s for lv, _, s in items[k + 1:] if lv <= level), None)
        end = last_page if nxt is None else max(start, nxt - 1)
        span = f"{start}" if end == start else f"{start}~{end}"
        cell = ("　└ " if level == 4 else "") + title.replace("|", "\\|")
        if offset is not None:
            b0, b1 = start + offset, end + offset
            book = (f"{b0}" if b0 == b1 else f"{b0}~{b1}") if b0 > 0 else "-"
            rows.append(f"| {cell} | {span} | {book} |")
        else:
            rows.append(f"| {cell} | {span} |")
    head = "| 장·절 | PDF 쪽 | 책 쪽 |\n|---|---|---|" if offset is not None else "| 장·절 | 쪽 |\n|---|---|"
    return "### 장·절 목차 (자동 생성)\n\n" + head + "\n" + "\n".join(rows)


_NUMBERED_RE = re.compile(r"^\s*(?:\d{1,2}[.)]?|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.?|[❶-❿➊-➓①-⑳])\s")
_PAGE_MARK_LINE_RE = re.compile(r"^<!-- p\.(\d+)(?: · 책 \d+쪽)? -->$")
_MIN_TOC_KEY = 4


_LABEL_ONLY_RE = re.compile(r"^(?:PART|CHAPTER|SECTION|CONTENTS|차례|목차)\s*\d*$", re.IGNORECASE)
_SENTENCE_TAIL_RE = re.compile(r"(?:니다|습니다|및|하여|하고|들을|으로|에서|을|를|이며)$")


def clean_toc_entries(entries: list[dict], doc_title: str = "") -> list[dict]:
    """차례 읽기(toc_headings)가 잘못 읽은 항목을 거른다 — 공통 파일은 고치지 않고 여기서 거른다.

    빼는 것: 'PART' 같은 표지 낱말만 있는 항목, 안내문 문장 조각(02번 '…정리하였습니다'),
    문서 제목과 같은 항목(05번 'FTA 원산지증명서 기관발급 가이드북').
    """
    title_key = _norm_repeat(doc_title)
    out = []
    for e in entries:
        t = " ".join(e["title"].split())
        key = _norm_repeat(t)
        if len(key) < _MIN_TOC_KEY or _LABEL_ONLY_RE.match(t):
            continue
        # 문서 제목 자체나 그 앞·뒤 조각(13번 '한·중 FTA /통상'·'가이드북')만 뺀다 —
        # 제목 가운데 글자인 장 제목(05번 '원산지증명서 기관발급')은 남긴다
        if title_key and (title_key.startswith(key) or title_key.endswith(key)):
            continue
        if not _NUMBERED_RE.match(t + " ") and (_SENTENCE_TAIL_RE.search(t) or t.count(" ") >= 4):
            continue
        out.append(e)
    return out


_PART_LABEL_RE = re.compile(r"^(?:PART|Part|CHAPTER|Chapter)")


def apply_toc_headings(body: str, entries: list[dict], toc_pages: list[int]) -> tuple[str, int]:
    """차례 항목과 글자가 같은 본문 줄을 제목으로 바꾼다 — 글자 크기로 못 잡은 장·절 제목 보완.

    entries·toc_pages: toc_headings.extract_toc_text 결과. 차례 쪽 뒤에서만, 차례 순서대로 찾는다.
    번호로 시작하는 항목('1. …', 'Ⅲ. …')은 '####', 나머지는 '###'. 이미 제목인 줄은 건드리지 않는다.
    반환: (바뀐 본문, 새로 붙인 제목 수)
    """
    if not entries:
        return body, 0
    lines = body.split("\n")
    start = 0
    last_toc = max(toc_pages) if toc_pages else 0
    for i, ln in enumerate(lines):
        m = _PAGE_MARK_LINE_RE.match(ln)
        if m and int(m.group(1)) > last_toc:
            start = i
            break
    # 장 표지 앞의 'PART 01'·'Chapter 2' 는 차례 항목에 없으므로 떼고 비교한다(05번)
    keys = [_PART_LABEL_RE.sub("", _norm_repeat(ln.lstrip("#"))) for ln in lines]

    def find(key: str, lo: int) -> int | None:
        for i in range(lo, len(lines)):
            if keys[i] == key and not lines[i].startswith((">", "|", "<!--", "!")):
                return i
        return None

    cursor, added = start, 0
    for e in entries:
        key = _norm_repeat(e["title"])
        if len(key) < _MIN_TOC_KEY:
            continue
        # 차례 순서대로 찾되, 앞 항목이 엉뚱한 뒤쪽 줄에 걸려 지나쳤으면 처음부터 다시 찾는다(14번 장 표지)
        i = find(key, cursor)
        if i is None:
            i = find(key, start)
            if i is None:
                continue
        else:
            cursor = i + 1
        ln = lines[i]
        if not ln.startswith("#"):
            level = 4 if _NUMBERED_RE.match(ln.lstrip("▶▷■□●○◆◇ ")) else 3
            lines[i] = "#" * level + " " + " ".join(ln.split())
            added += 1
    return "\n".join(lines), added


def strip_repeated_lines(text: str, repeated: set[str]) -> str:
    """블록에서 반복 머리글 줄만 지운다 — '무역보험 제도안내' + '5 -Ⅰ 단기수출보험' 처럼 묶인 머리글(08번)."""
    return "\n".join(ln for ln in text.splitlines() if _norm_repeat(ln) not in repeated).strip()


def is_repeated_margin_block(text: str, repeated: set[str], at_margin: bool = False) -> bool:
    """블록의 모든 줄이 반복 머리글이면 True.

    at_margin(블록이 쪽 위·아래 가장자리에 있음)이면 한 머리글이 두 줄로 접힌 블록도 True(01번 p20).
    본문 자리의 장 표지 제목('Ⅱ / 중국 AI 산업과 … / 핵심 경쟁력', 13번 p79)은 머리글과 글자가 같아도 남긴다.
    """
    lines = [_norm_repeat(ln) for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    if not lines:
        return False
    return all(ln in repeated for ln in lines) or (at_margin and "".join(lines) in repeated)

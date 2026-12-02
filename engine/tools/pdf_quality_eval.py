"""PDF→MD 변환 품질 측정 — 원본 PDF 글자 레이어와 변환 MD 를 기계 대조한다.

사용:
    python -X utf8 tools/pdf_quality_eval.py --pdf-dir <PDF 폴더> --md-dir <MD 폴더> --out <결과.json>
    python -X utf8 tools/pdf_quality_eval.py --compare <이전.json> <이후.json>

측정 항목(파일별) — intent 2026-12-01 PDF변환품질개선 성공 기준과 같은 번호:
    word_match / number_match  : PDF 낱말·숫자가 MD 에 들어 있는 비율(개수 기준)          → 기준 10
    *_body                     : 위 값에서 변환기가 일부러 지우는 반복 머리글·쪽 옆 탭 줄을 원문에서도 뺀 값
    page_marks / text_pages    : <!-- p.N --> 주석 수 / 글자가 있는 쪽 수                  → 기준 1
    toc_entries / toc_found    : 차례 항목 수 / 그 가운데 MD 제목 줄로 들어간 수          → 기준 2
    headings                   : 본문 안 제목 줄 수(변환기 틀 제목 제외)
    low_text_pages             : 글자 50자 미만 쪽 수                                       → 기준 3
    image_links / fake_tables  : 그림 연결 수 / '열 2' 가짜 표 수                           → 기준 4·6
    repeated_header_lines      : PDF 쪽 위·아래 영역에 3쪽 이상 반복되는 줄이 MD 에 남은 수 → 기준 8
    meta_*                     : 제목·날짜·태그 점검                                        → 기준 9
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import fitz  # noqa: E402

from core import toc_headings  # noqa: E402
from core.pdf_headings import _norm_repeat as norm_repeat, clean_toc_entries, norm_line, repeated_margin_lines  # noqa: E402

_WORD_RE = re.compile(r"[가-힣A-Za-z]{2,}")
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
_PAGE_MARK_RE = re.compile(r"^<!-- p\.(\d+)(?: · 책 \d+쪽)? -->$", re.M)
_TEMPLATE_HEADINGS = ("문서 개요", "본문 내용", "표 및 데이터", "추출 품질 및 검토 사항", "원본 정보", "장·절 목차 (자동 생성)")
_LOW_TEXT = 50


def _norm(s: str) -> str:
    return norm_line(s)


def _match_ratio(src: list[str], dst: list[str]) -> float:
    if not src:
        return 1.0
    have = Counter(dst)
    hit = sum(min(n, have[w]) for w, n in Counter(src).items())
    return round(hit / len(src), 4)


def _near_date(a: str, b: str) -> bool:
    """두 날짜(YYYY-MM-DD)가 하루 이내면 True — 변환 시각이 작성일자에 들어간 것(UTC/한국 시간 차 포함)."""
    import datetime as dt
    try:
        return abs((dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days) <= 1
    except ValueError:
        return False


def _split_md(md: str) -> tuple[str, str]:
    """(front matter, 본문)"""
    m = re.match(r"^---\s*\n.*?\n---\s*\n", md, re.S)
    return (m.group(0), md[m.end():]) if m else ("", md)


def _header_candidates(doc) -> set[str]:
    """쪽 위 12%·아래 12% 영역에서 3쪽 이상 똑같이 반복되는 줄(정규화)."""
    seen: Counter = Counter()
    for page in doc:
        h = page.rect.height
        lines = set()
        for b in page.get_text("blocks"):
            if b[6] != 0:
                continue
            if b[3] <= h * 0.12 or b[1] >= h * 0.88:
                for ln in b[4].splitlines():
                    n = _norm(ln)
                    if len(n) >= 6 and not n.isdigit():
                        lines.add(n)
        seen.update(lines)
    return {ln for ln, c in seen.items() if c >= 3}


def measure(pdf: Path, md_path: Path) -> dict:
    doc = fitz.open(pdf)
    page_texts = [p.get_text() for p in doc]
    pdf_text = "\n".join(page_texts)
    # 반복 머리글·바닥글·쪽 옆 탭은 변환기가 일부러 지우므로, 그 줄을 뺀 원문과도 대조한다
    rep = repeated_margin_lines(doc)
    pdf_text_body = "\n".join(ln for ln in pdf_text.splitlines() if norm_repeat(ln) not in rep)
    fm, body = _split_md(md_path.read_text(encoding="utf-8"))

    headings = [ln.lstrip("#").strip() for ln in body.splitlines() if re.match(r"^#{1,6} ", ln)]
    doc_title = headings[0] if headings else ""
    body_headings = [h for h in headings[1:] if h not in _TEMPLATE_HEADINGS]

    entries, _toc_pages = toc_headings.extract_toc_text(page_texts)
    entries = clean_toc_entries(entries, doc_title)
    # 번호('1.'·'Ⅲ.')는 제목 앞이나 뒤로 갈라져 나오기도 해서(14번 '성실신고는 … 필수입니다 1') 글자만 비교한다
    heading_norms = [norm_repeat(h) for h in body_headings]
    toc_found = 0
    for e in entries:
        t = norm_repeat(e["title"])
        if t and any(t in h or h in t for h in heading_norms if h):
            toc_found += 1

    # 제목(#)·장·절 목차 표(|)·도해 블록(>) 줄은 머리글과 글자가 같아도 본문 구조라 세지 않는다
    md_lines_norm = Counter(_norm(ln) for ln in body.splitlines() if not ln.lstrip().startswith(("#", "|", ">")))
    repeated = sum(md_lines_norm[c] for c in _header_candidates(doc))

    def fm_get(key: str) -> str:
        m = re.search(rf'^{key}:\s*"?(.*?)"?\s*$', fm, re.M)
        return m.group(1) if m else ""

    tags = re.findall(r"^  - \"?(.+?)\"?\s*$", fm.split("tags:")[1].split("aliases:")[0], re.M) if "tags:" in fm else []
    m_date = re.search(r"^- 작성·시행일자:\s*(.*)$", body, re.M)
    written = m_date.group(1).strip() if m_date else ""

    return {
        "file": pdf.name,
        "pages": len(doc),
        "text_pages": sum(1 for t in page_texts if t.strip()),
        "low_text_pages": sum(1 for t in page_texts if len(t.strip()) < _LOW_TEXT),
        "word_match": _match_ratio(_WORD_RE.findall(pdf_text), _WORD_RE.findall(body)),
        "word_match_body": _match_ratio(_WORD_RE.findall(pdf_text_body), _WORD_RE.findall(body)),
        "number_match": _match_ratio(_NUM_RE.findall(pdf_text), _NUM_RE.findall(body)),
        # 쪽 옆 탭('PART 01~04', 05번)처럼 일부러 지운 줄의 숫자를 원문에서도 뺀 값
        "number_match_body": _match_ratio(_NUM_RE.findall(pdf_text_body), _NUM_RE.findall(body)),
        "page_marks": len(_PAGE_MARK_RE.findall(body)),
        "headings": len(body_headings),
        "toc_entries": len(entries),
        "toc_found": toc_found,
        "image_links": len(re.findall(r"!\[[^\]]*\]\([^)]+\)", body)),
        "fake_tables": len(re.findall(r"\|\s*열 2\s*\|", body)),
        "repeated_header_lines": repeated,
        "md_lines": body.count("\n"),
        "meta_title": doc_title,
        "meta_title_bad": bool(re.search(r"www\.|https?://|발간등록번호", doc_title)),
        "meta_written": written,
        "meta_written_is_converted": _near_date(written[:10], fm_get("converted")),
        "meta_bad_tags": [t for t in tags if t.lower() in ("www", "go", "kr", "com", "http", "https") or re.search(r"[가-힣]{2,}(을|를|은|는|이|가|의|에|와|과|로)$", t)],
    }


def run(pdf_dir: Path, md_dir: Path, out: Path | None) -> list[dict]:
    rows = []
    for pdf in sorted(pdf_dir.glob("*.pdf")):
        md = md_dir / (pdf.stem + ".md")
        if not md.exists():
            print(f"[건너뜀] MD 없음: {pdf.name}")
            continue
        rows.append(measure(pdf, md))
    _print(rows)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"저장: {out}")
    return rows


def _print(rows: list[dict]) -> None:
    print("파일 | 쪽 | 낱말 | 숫자(머리글 뺀) | 쪽표지/글자쪽 | 제목 | 차례복원 | 그림 | 가짜표 | 반복머리글 | 제목불량 | 날짜=변환일 | 불량태그")
    for r in rows:
        print(
            f"{r['file'][:2]} | {r['pages']} | {r['word_match']:.3f} | {r['number_match']:.3f}({r['number_match_body']:.3f}) | "
            f"{r['page_marks']}/{r['text_pages']} | {r['headings']} | {r['toc_found']}/{r['toc_entries']} | "
            f"{r['image_links']} | {r['fake_tables']} | {r['repeated_header_lines']} | "
            f"{'예' if r['meta_title_bad'] else '-'} | {'예' if r['meta_written_is_converted'] else '-'} | {len(r['meta_bad_tags'])}"
        )


def compare(before: Path, after: Path) -> None:
    b = {r["file"]: r for r in json.loads(before.read_text(encoding="utf-8"))}
    a = {r["file"]: r for r in json.loads(after.read_text(encoding="utf-8"))}
    print("파일 | 낱말 전→후(차) | 머리글 뺀 낱말 전→후(차) | 숫자 전→후 | 머리글 뺀 숫자 후 | 쪽표지 | 제목 전→후 | 차례복원 | 그림 | 가짜표 전→후 | 반복머리글 전→후")
    for f, ra in a.items():
        rb = b.get(f)
        if not rb:
            continue
        dw = ra["word_match"] - rb["word_match"]
        wb_b, wb_a = rb.get("word_match_body", rb["word_match"]), ra.get("word_match_body", ra["word_match"])
        dwb = wb_a - wb_b
        flag = " ⚠" if dwb < -0.01 else ""
        print(
            f"{f[:2]} | {rb['word_match']:.3f}→{ra['word_match']:.3f} ({dw:+.3f}) | "
            f"{wb_b:.3f}→{wb_a:.3f} ({dwb:+.3f}){flag} | "
            f"{rb['number_match']:.3f}→{ra['number_match']:.3f} | {ra.get('number_match_body', ra['number_match']):.3f} | {ra['page_marks']}/{ra['text_pages']} | "
            f"{rb['headings']}→{ra['headings']} | {ra['toc_found']}/{ra['toc_entries']} | {ra['image_links']} | "
            f"{rb['fake_tables']}→{ra['fake_tables']} | {rb['repeated_header_lines']}→{ra['repeated_header_lines']}"
        )


def main() -> int:
    ap = argparse.ArgumentParser(description="PDF→MD 변환 품질 측정")
    ap.add_argument("--pdf-dir", type=Path)
    ap.add_argument("--md-dir", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--compare", nargs=2, type=Path, metavar=("BEFORE", "AFTER"))
    args = ap.parse_args()
    if args.compare:
        compare(*args.compare)
        return 0
    if not (args.pdf_dir and args.md_dir):
        ap.error("--pdf-dir 와 --md-dir 가 필요합니다")
    run(args.pdf_dir, args.md_dir, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

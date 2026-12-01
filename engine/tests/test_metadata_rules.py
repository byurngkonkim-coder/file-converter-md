"""메타데이터 규칙 — 제목·작성일자·태그·날짜 (intent 2026-12-01 PDF변환품질개선, 성공 기준 9)."""
import datetime as dt
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.frontmatter_builder import build_frontmatter
from core.markdown_formatter import format_markdown_document
from core.metadata_extractor import build_tags, extract_doc_date, extract_title, is_weak_title


# ── 제목 ──────────────────────────────────────────────────────────────
def test_weak_titles_are_detected():
    for t in ("www.customs.go.kr 발간등록번호", "www.ksure.or.kr", "Vol. 09", "KOTRA 자료 23-092", "FTA 콜센터 1"):
        assert is_weak_title(t), t
    for t in ("FTA 원산지증명서 기관발급 가이드북", "수출, 더 이상 어렵지 않아요", "무역보험 제도안내"):
        assert not is_weak_title(t), t


def test_title_skips_url_line_and_uses_filename():
    text = "www.customs.go.kr 발간등록번호\n11-1220000-100019-14\n본문 시작"
    title = extract_title(text, "14_관세청_수출입기업 성실신고 가이드북(2025.12).pdf")
    assert "www" not in title and "발간등록번호" not in title
    assert "성실신고 가이드북" in title


def test_title_prefers_hint_from_cover_page():
    text = "KOTRA 자료 23-092\n본문"
    assert extract_title(text, "01_KOTRA_x.pdf", hint="수출, 더 이상 어렵지 않아요") == "수출, 더 이상 어렵지 않아요"


def test_weak_hint_falls_back():
    title = extract_title("Vol. 09\n본문", "07_한국원산지정보원_초보 수출기업 FTA 활용 가이드(2025.11).pdf", hint="Vol. 09")
    assert "FTA 활용 가이드" in title


def test_title_from_plain_text_still_works():
    assert extract_title("# 2026년 3분기 사업 결과 보고서\n\n본문", "fallback.docx") == "2026년 3분기 사업 결과 보고서"


# ── 작성일자 ──────────────────────────────────────────────────────────
def test_doc_date_from_publication_line():
    assert extract_doc_date("머리말\n2024년 10월 31일 발행\n", "05_x.pdf") == "2024-10-31"


def test_doc_date_from_filename():
    assert extract_doc_date("본문만 있음", "14_관세청_성실신고 가이드북(2025.12).pdf") == "2025-12"
    assert extract_doc_date("본문만 있음", "02_중기부_수출지원가이드_2026.pdf") == "2026"


def test_doc_date_unknown():
    assert extract_doc_date("본문만 있음", "04_관세청_수출신고 간단하게 하는 꿀팁.pdf") == "미상"


def test_written_date_is_not_conversion_time():
    md = format_markdown_document(
        title="t", source_file="a.pdf", source_path="a.pdf", doc_category="c", topics=["x"],
        description="d", body_content="본문",
    )
    line = re.search(r"^- 작성·시행일자: (.*)$", md, re.M).group(1)
    assert line == "미상"
    md2 = format_markdown_document(
        title="t", source_file="a.pdf", source_path="a.pdf", doc_category="c", topics=["x"],
        description="d", body_content="본문", written_date="2025-12",
    )
    assert "- 작성·시행일자: 2025-12" in md2


def test_created_date_is_local_not_utc():
    fm = build_frontmatter(doc_id="d", title="t", source_file="a.pdf", source_path="a.pdf", source_type="pdf")
    created = re.search(r"^created: (\S+)$", fm, re.M).group(1)
    assert created == dt.date.today().isoformat()


# ── 태그 ──────────────────────────────────────────────────────────────
def test_tags_drop_url_parts():
    tags = build_tags("본문 내용입니다.", title="www.customs.go.kr 성실신고 가이드북")
    assert not {"www", "go", "kr", "customs"} & {t.lower() for t in tags}
    assert "성실신고" in tags


def test_tags_strip_particles():
    tags = build_tags("본문 내용입니다.", title="FTA 기업지원을 위한 원산지 인증수출자 수출신고는")
    assert "기업지원" in tags and "기업지원을" not in tags
    assert "수출신고" in tags and "수출신고는" not in tags


def test_tags_keep_nouns_ending_like_particles():
    tags = build_tags("본문 내용입니다.", title="수출길라잡이 국가 평가")
    assert "수출길라잡이" in tags


def test_tags_drop_predicates_and_uppercase_stopwords():
    tags = build_tags("본문 내용입니다.", title="PART 성실신고 있습니다 확인하세요")
    assert tags == ["성실신고"]


def test_page_mark_is_not_used_as_title():
    from core.batch_runner import _PAGE_MARK_LINE_RE
    body = "<!-- p.1 -->\nVol. 09\n본문"
    title = extract_title(_PAGE_MARK_LINE_RE.sub("", body), "07_한국원산지정보원_초보 수출기업 FTA 활용 가이드(2025.11).pdf", hint="Vol. 09")
    assert "p.1" not in title and "FTA 활용 가이드" in title

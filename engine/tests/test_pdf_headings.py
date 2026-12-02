"""장·절 제목 판별과 반복 머리글 (intent 2026-12-01 PDF변환품질개선, 성공 기준 2·8)."""
import sys
from pathlib import Path

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.pdf_headings import heading_level, is_repeated_margin_block, repeated_margin_lines


def test_heading_level_by_font_size():
    assert heading_level("1. 수출계약", 20, 10) == 3
    assert heading_level("FTA 원산지증명서 발급 절차", 13, 10) == 4
    assert heading_level("일반 본문 문장", 10, 10) == 0


def test_title_region_gives_low_level_heading_for_body_size_text():
    assert heading_level("기관발급 vs 자율발급", 10, 10, in_title_region=True) == 5


def test_sentences_bullets_and_numbers_are_not_headings():
    assert heading_level("수출자는 서류를 제출한다.", 20, 10) == 0
    assert heading_level("• 신청은 관세청에서", 20, 10) == 0
    assert heading_level("2025. 12.", 20, 10) == 0
    assert heading_level("www.customs.go.kr", 20, 10) == 0
    assert heading_level("가" * 70, 20, 10) == 0


def _doc_with_running_header(pages=4):
    doc = fitz.open()
    for i in range(pages):
        p = doc.new_page(width=595, height=842)
        p.insert_text((60, 40), "Customs Guide Book Header", fontsize=9)
        p.insert_text((60, 400), f"Body text of page {i + 1} is unique here.", fontsize=10)
        p.insert_text((290, 820), str(i + 1), fontsize=9)
    return doc


def test_repeated_margin_lines_found_and_body_kept():
    doc = _doc_with_running_header()
    rep = repeated_margin_lines(doc)
    assert "CustomsGuideBookHeader" in rep
    assert is_repeated_margin_block("Customs Guide Book Header", rep)
    assert not is_repeated_margin_block("Body text of page 1 is unique here.", rep)


def test_header_on_two_pages_is_not_repeated():
    assert "CustomsGuideBookHeader" not in repeated_margin_lines(_doc_with_running_header(pages=2))


def test_bullet_variants_are_not_headings():
    for t in ("○ 의의", "◯ 의의", "ㅇ 감면대상", "o 의의"):
        assert heading_level(t, 20, 10, in_title_region=True) == 0, t


def test_running_header_with_page_number_is_repeated():
    doc = fitz.open()
    for i in range(4):
        p = doc.new_page(width=595, height=842)
        p.insert_text((60, 40), f"{i + 10} Customs Guide For Investors", fontsize=9)
        p.insert_text((60, 400), f"Body text of page {i + 1} is unique here.", fontsize=10)
    rep = repeated_margin_lines(doc)
    assert is_repeated_margin_block("13 Customs Guide For Investors", rep)


def test_running_header_wrapped_into_two_lines_is_repeated():
    # 01번 p10: 머리글 'Korea Trade-Investment Promotion Agency' 가 한 블록 안에서 두 줄로 접혀 나온다
    rep = {"KoreaTradeInvestmentPromotionAgency"}
    assert is_repeated_margin_block("Korea Trade-Investment\nPromotion Agency", rep, at_margin=True)
    assert not is_repeated_margin_block("Korea Trade-Investment\nPromotion Agency 해외무역관 안내", rep, at_margin=True)
    # 본문 자리의 장 표지 제목은 머리글과 글자가 같아도 남긴다(13번 p79)
    assert not is_repeated_margin_block("Korea Trade-Investment\nPromotion Agency", rep)


def test_toc_entries_become_headings_after_toc_pages():
    from core.pdf_headings import apply_toc_headings
    body = "\n".join([
        "<!-- p.2 -->", "수출신고가 무엇인가요? 3", "1. 수입통관은 이렇게 하세요 5",
        "<!-- p.3 -->", "수출신고가 무엇인가요?", "본문 문장입니다.",
        "<!-- p.5 -->", "1. 수입통관은 이렇게 하세요", "> 글자: 수출신고가 무엇인가요?",
    ])
    entries = [{"title": "수출신고가 무엇인가요?", "level": 1}, {"title": "1. 수입통관은 이렇게 하세요", "level": 1}]
    out, n = apply_toc_headings(body, entries, [2])
    lines = out.split("\n")
    assert n == 2
    assert lines[1] == "수출신고가 무엇인가요? 3"                 # 차례 쪽은 그대로
    assert lines[4] == "### 수출신고가 무엇인가요?"
    assert lines[7] == "#### 1. 수입통관은 이렇게 하세요"
    assert lines[8].startswith("> 글자:")                        # 도해 블록은 그대로


def test_toc_headings_keep_existing_headings():
    from core.pdf_headings import apply_toc_headings
    out, n = apply_toc_headings("<!-- p.3 -->\n#### 수입통관 안내", [{"title": "수입통관 안내", "level": 1}], [2])
    assert n == 0 and out.endswith("#### 수입통관 안내")


def test_strip_repeated_lines_keeps_other_lines():
    from core.pdf_headings import strip_repeated_lines
    rep = {"무역보험제도안내"}
    assert strip_repeated_lines("무역보험 제도안내\n5 -Ⅰ 단기수출보험(선적후)", rep) == "5 -Ⅰ 단기수출보험(선적후)"
    assert strip_repeated_lines("무역보험 제도안내", rep) == ""


def test_clean_toc_entries_drops_misread_items():
    from core.pdf_headings import clean_toc_entries
    ents = [{"title": t, "level": 1} for t in (
        "PART", "UNI-PASS 활용 준비", "증명의 총 7가지로 정리하였습니다", "기획영역은 무역을 시작하기 전 준비단계 및",
        "❷ 인증/특허지원", "FTA 원산지증명서 기관발급 가이드북", "1. 수입통관은 이렇게 하세요")]
    kept = [e["title"] for e in clean_toc_entries(ents, "FTA 원산지증명서 기관발급 가이드북")]
    assert kept == ["UNI-PASS 활용 준비", "❷ 인증/특허지원", "1. 수입통관은 이렇게 하세요"]


def test_toc_entry_inside_doc_title_is_kept_but_title_pieces_dropped():
    from core.pdf_headings import clean_toc_entries
    # 05번 PART 02 '원산지증명서 기관발급' 은 문서 제목 가운데 글자지만 실제 장 제목이다
    ents = [{"title": "원산지증명서 기관발급", "level": 1}]
    assert len(clean_toc_entries(ents, "FTA 원산지증명서 기관발급 가이드북")) == 1
    # 13번: 문서 제목의 앞·뒤 조각은 차례 항목이 아니다
    ents = [{"title": t, "level": 1} for t in ("한·중 FTA /통상", "가이드북")]
    assert clean_toc_entries(ents, "한·중 FTA /통상 가이드북") == []


def test_toc_heading_found_after_part_label():
    from core.pdf_headings import apply_toc_headings
    # 05번: 본문 장 표지는 'PART 01 UNI-PASS 활용 준비', 차례 항목은 'UNI-PASS 활용 준비'
    body = "<!-- p.3 -->\n차례\n<!-- p.5 -->\nPART 01 UNI-PASS 활용 준비\n본문\n"
    out, added = apply_toc_headings(body, [{"title": "UNI-PASS 활용 준비", "level": 1}], [3])
    assert added == 1 and "### PART 01 UNI-PASS 활용 준비" in out


def test_toc_heading_found_again_when_cursor_passed():
    from core.pdf_headings import apply_toc_headings
    body = "<!-- p.3 -->\n수입통관 안내\n본문\n1. 수입통관은 이렇게 하세요\n<!-- p.9 -->\n수입통관 안내 문구 아님\n"
    ents = [{"title": "1. 수입통관은 이렇게 하세요", "level": 1}, {"title": "수입통관 안내", "level": 1}]
    out, n = apply_toc_headings(body, ents, [2])
    assert n == 2 and "### 수입통관 안내" in out


def test_section_table_with_page_ranges_and_book_pages():
    from core.pdf_headings import section_table
    body = "\n".join([
        "<!-- p.10 · 책 8쪽 -->", "### 제1절 송금방식", "본문",
        "<!-- p.12 · 책 10쪽 -->", "#### 1. 사전송금", "본문",
        "<!-- p.15 · 책 13쪽 -->", "### 제2절 추심", "본문",
        "<!-- p.17 · 책 15쪽 -->", "본문",
    ])
    t = section_table(body, offset=-2)
    assert "| 장·절 | PDF 쪽 | 책 쪽 |" in t
    assert "| 제1절 송금방식 | 10~14 | 8~12 |" in t
    assert "| 　└ 1. 사전송금 | 12~14 | 10~12 |" in t
    assert "| 제2절 추심 | 15~17 | 13~15 |" in t


def test_section_table_without_offset_and_empty():
    from core.pdf_headings import section_table
    assert "| 제목 | 3 |" in section_table("<!-- p.3 -->\n### 제목\n본문")
    assert section_table("<!-- p.3 -->\n본문") == ""


def test_printed_page_offset_from_footer_numbers():
    from core.pdf_headings import printed_page_offset
    doc = fitz.open()
    for i in range(6):
        p = doc.new_page(width=595, height=842)
        p.insert_text((60, 400), "Body text", fontsize=10)
        p.insert_text((60, 820), f"{i - 1} • Customs", fontsize=9)     # PDF 1쪽 = 책 -1쪽 … → 차이 −2
    assert printed_page_offset(doc) == -2


def test_emphasis_sentence_fragments_are_not_headings():
    assert heading_level("수출신고 전에 반드시 관계기관에 사전 수출허가를", 20, 10) == 0
    assert heading_level("수출신고서를 작성합니다. (관련서류는 3년간 보관)", 20, 10) == 0
    assert heading_level("수출요건확인은 무엇인가요?", 20, 10) == 3


def test_section_table_skips_toc_pages():
    from core.pdf_headings import section_table
    t = section_table("<!-- p.3 -->\n### CONTENTS\n<!-- p.4 -->\n### 본문 제목\n본문", skip_pages=[3])
    assert "CONTENTS" not in t and "| 본문 제목 | 4 |" in t


def test_fragment_starting_with_particle_and_contents_label():
    assert heading_level("으로 처리하는 시스템", 20, 10) == 0
    assert heading_level("CONTENTS CONTENTS", 20, 10) == 0
    assert heading_level("2024 수출희망기업을 위한 수출길라잡이", 20, 10) == 3

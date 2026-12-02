"""그림·도해 블록 (intent 2026-12-01 PDF변환품질개선, 성공 기준 4·5·6).

표본 PDF 가 있는 PC 에서는 실물 표본 쪽으로, 없으면 건너뛴다. 규칙 함수는 합성 자료로 늘 검사한다.
"""
import glob
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import figure_blocks as fb
from core import layout_regions as lr


# ── 규칙 함수 ──────────────────────────────────────────────────────────
def _w(x0, y0, text, w=30, h=10):
    return (x0, y0, x0 + w, y0 + h, text, 0, 0, 0)


def test_linear_flow_horizontal_steps():
    words = [
        _w(10, 10, "STEP"), _w(42, 10, "1", w=6), _w(110, 10, "STEP"), _w(142, 10, "2", w=6),
        _w(210, 10, "STEP"), _w(242, 10, "3", w=6),
        _w(10, 40, "수출"), _w(42, 40, "물품"), _w(10, 52, "확인"),
        _w(110, 40, "자료"), _w(142, 40, "준비"),
        _w(210, 40, "신청"), _w(210, 52, "발급"),
    ]
    assert fb.linear_flow(words) == ["수출 물품 확인", "자료 준비", "신청 발급"]


def test_linear_flow_needs_consecutive_steps():
    words = [_w(10, 10, "STEP"), _w(42, 10, "1", w=6), _w(110, 10, "STEP"), _w(142, 10, "3", w=6), _w(10, 40, "가나")]
    assert fb.linear_flow(words) == []


def test_classify_decoration():
    f = fb.Figure(page_no=1, index=1, rect=(0, 0, 100, 100), items=[("UNI-PASS", (0, 0, 1, 1))])
    assert fb.classify(f) == fb.KIND_DECOR


def test_classify_raster_form_by_ocr():
    f = fb.Figure(page_no=1, index=1, rect=(0, 0, 100, 100), is_raster=True, ocr_text="자재명세서 " * 20)
    assert fb.classify(f) == fb.KIND_FORM


def test_classify_vector_flow_by_short_labels():
    items = [(t, (0, 0, 1, 1)) for t in ("개설은행", "통지은행", "수입상", "수출상", "L/C 개설 신청", "매매계약의 체결")]
    f = fb.Figure(page_no=1, index=1, rect=(0, 0, 100, 100), items=items)
    assert fb.classify(f) == fb.KIND_FLOW


def test_render_block_keeps_text_and_links_image():
    f = fb.Figure(page_no=14, index=1, rect=(0, 0, 1, 1), items=[("개설은행", ()), ("통지은행", ())], kind=fb.KIND_FLOW)
    block = fb.render_block(f)
    assert block.splitlines()[0] == "> [도해 p.14 — 흐름도]"
    assert "> 글자: 개설은행 / 통지은행" in block
    assert f"({'<'}{fb.IMG_DIR_TOKEN}/p14_1.png>)" in block


def test_decoration_returns_plain_text_only():
    f = fb.Figure(page_no=4, index=1, rect=(0, 0, 1, 1), items=[("원산지 인증수출자 실무가이드북", ())], kind=fb.KIND_DECOR)
    assert fb.render_block(f) == "원산지 인증수출자 실무가이드북"


# ── 실물 표본 ──────────────────────────────────────────────────────────
_SAMPLE_DIR = Path("D:/00 전자무역기획실/무역AI_초보수출기업/wiki/설계안/수출여정_문서샘플수집/09_외부검토자료/무역실무_배포자료")
_SAMPLES = [  # (파일 앞 2자리, 쪽, 기대 종류 — None 이면 도해 블록이 없어야 함)
    ("03", 14, fb.KIND_FLOW),
    ("07", 10, fb.KIND_FLOW),
    ("05", 35, fb.KIND_FORM),
    ("06", 49, fb.KIND_FORM),
    ("01", 69, fb.KIND_CHART),
    ("01", 68, None),
    ("06", 4, None),
]


@pytest.mark.parametrize("key,page_no,expected", _SAMPLES)
def test_sample_pages(key, page_no, expected):
    files = glob.glob(str(_SAMPLE_DIR / f"{key}_*.pdf"))
    if not files or not lr.is_available():
        pytest.skip("표본 PDF 또는 rapid-layout 없음")
    import fitz
    from adapters.pdf_adapter import DocContext, _finish_figures, extract_pdf_page
    from core.pdf_headings import body_font_size, repeated_margin_lines

    doc = fitz.open(files[0])
    ctx = DocContext(body_size=body_font_size(doc), repeated=repeated_margin_lines(doc))
    text = extract_pdf_page(doc[page_no - 1], ctx)
    figs = [f for f in _finish_figures(doc, ctx.figures) if f.kind != fb.KIND_DECOR]
    if expected is None:
        assert not figs, [(f.kind, f.rect) for f in figs]
    else:
        assert any(f.kind == expected for f in figs), [(f.kind, f.rect) for f in figs]
        assert "| 열 2 |" not in text
    if key == "07":
        flow = next(f for f in figs if f.kind == fb.KIND_FLOW).flow
        assert len(flow) == 5 and flow[0].startswith("수출 물품")


def test_pick_caption_prefers_figure_title_then_heading():
    cands = [
        (100, 112, 50, 300, "제1절 송금방식", True),
        (180, 190, 60, 200, "【 그림 4-1 】 INCOTERMS 11가지 조건", True),
    ]
    assert fb.pick_caption((50, 200, 400, 500), cands) == "그림 4-1 INCOTERMS 11가지 조건"
    assert fb.pick_caption((50, 400, 400, 600), cands[:1]) == "제1절 송금방식"
    assert fb.pick_caption((50, 50, 400, 90), cands) == ""


def test_assign_names_uses_caption_and_dedupes():
    figs = [fb.Figure(page_no=146, index=1, rect=(0, 0, 1, 1), caption="사전송금 흐름도"),
            fb.Figure(page_no=146, index=2, rect=(0, 0, 1, 1), caption="사전송금 흐름도"),
            fb.Figure(page_no=150, index=1, rect=(0, 0, 1, 1))]
    fb.assign_names(figs)
    assert [f.file_name for f in figs] == ["p146_사전송금_흐름도.png", "p146_2_사전송금_흐름도.png", "p150_1.png"]
    figs[0].kind = fb.KIND_FLOW
    block = fb.render_block(figs[0])
    assert block.splitlines()[0] == "> [도해 p.146 — 흐름도] 사전송금 흐름도"
    assert "![사전송금 흐름도](<" in block


def test_running_header_inside_decorative_table_is_dropped():
    # 01번 p10·66·100: 장식 격자를 find_tables 가 표로 잡아 반복 머리글이 표 경로로 새어 나왔다
    files = glob.glob(str(_SAMPLE_DIR / "01_*.pdf"))
    if not files:
        pytest.skip("표본 PDF 없음")
    import fitz
    from adapters.pdf_adapter import DocContext, extract_pdf_page
    from core.pdf_headings import body_font_size, repeated_margin_lines

    doc = fitz.open(files[0])
    ctx = DocContext(body_size=body_font_size(doc), repeated=repeated_margin_lines(doc), use_layout=False)
    assert "Korea Trade-Investment" not in extract_pdf_page(doc[9], ctx)


def test_chapter_title_matching_running_header_is_kept():
    # 13번 p79: 본문 자리의 장 표지 제목은 쪽 위 머리글과 글자가 같아도 남긴다
    files = glob.glob(str(_SAMPLE_DIR / "13_*.pdf"))
    if not files:
        pytest.skip("표본 PDF 없음")
    import fitz
    from adapters.pdf_adapter import DocContext, extract_pdf_page
    from core.pdf_headings import body_font_size, repeated_margin_lines

    doc = fitz.open(files[0])
    ctx = DocContext(body_size=body_font_size(doc), repeated=repeated_margin_lines(doc), use_layout=False)
    assert "핵심 경쟁력" in extract_pdf_page(doc[78], ctx)


def test_text_in_undetected_table_cell_is_kept():
    # 05번 p61: 문의처 표 2행의 전화번호 칸을 find_tables 가 칸으로 못 잡아(None) 번호가 사라졌다
    files = glob.glob(str(_SAMPLE_DIR / "05_*.pdf"))
    if not files:
        pytest.skip("표본 PDF 없음")
    import fitz
    from adapters.pdf_adapter import DocContext, extract_pdf_page
    from core.pdf_headings import body_font_size, repeated_margin_lines

    doc = fitz.open(files[0])
    ctx = DocContext(body_size=body_font_size(doc), repeated=repeated_margin_lines(doc), use_layout=False)
    text = extract_pdf_page(doc[60], ctx)
    assert "042-714-7535" in text and "042-936-3528" in text
    assert text.count("042-936-3528") == 1


def test_large_section_title_matching_running_header_is_kept():
    # 03번 p16: 쪽 위에서 시작하는 큰 장 제목(24.8pt)은 두 줄로 접혀도 머리글로 보지 않는다
    files = glob.glob(str(_SAMPLE_DIR / "03_*.pdf"))
    if not files:
        pytest.skip("표본 PDF 없음")
    import fitz
    from adapters.pdf_adapter import DocContext, extract_pdf_page
    from core.pdf_headings import body_font_size, repeated_margin_lines

    doc = fitz.open(files[0])
    ctx = DocContext(body_size=body_font_size(doc), repeated=repeated_margin_lines(doc), use_layout=False)
    assert "수출지원사업 통합 안내" in extract_pdf_page(doc[15], ctx)

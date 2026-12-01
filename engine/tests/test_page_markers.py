"""쪽 표시 <!-- p.N --> (intent 2026-12-01 PDF변환품질개선, 성공 기준 1)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.text_postprocessor import join_pages_with_marks, postprocess_markdown, refine_plain_content

MARK = re.compile(r"^<!-- p\.(\d+) -->$", re.M)


def test_one_mark_per_text_page_and_none_for_empty():
    body = join_pages_with_marks([(1, "첫 쪽 문장입니다."), (2, ""), (3, "셋째 쪽 문장입니다.")])
    assert MARK.findall(body) == ["1", "3"]


def test_mark_sits_on_its_own_line_before_page_text():
    body = join_pages_with_marks([(1, "첫 쪽 문장입니다."), (2, "둘째 쪽 문장입니다.")])
    assert body == "<!-- p.1 -->\n첫 쪽 문장입니다.\n\n<!-- p.2 -->\n둘째 쪽 문장입니다."


def test_paragraph_continuing_across_pages_is_joined_and_mark_goes_before_it():
    pages = [(1, "앞 문단입니다.\n\n수출자는 선적을 마친 뒤 은행에"), (2, "서류를 제출한다.\n\n다음 문단입니다.")]
    body = join_pages_with_marks(pages)
    assert "수출자는 선적을 마친 뒤 은행에 서류를 제출한다." in body          # 문장이 끊기지 않는다
    lines = body.splitlines()
    i = lines.index("<!-- p.2 -->")
    assert lines[i + 1].startswith("수출자는 선적을")                          # 주석은 그 문단 앞
    assert MARK.findall(body) == ["1", "2"]


def test_single_paragraph_page_keeps_mark_order():
    pages = [(1, "가나다라 문장이 계속"), (2, "이어지고 또 계속"), (3, "이어져서 끝난다.")]
    body = join_pages_with_marks(pages)
    assert MARK.findall(body) == ["1", "2", "3"]
    assert "가나다라 문장이 계속 이어지고 또 계속 이어져서 끝난다." in body


def test_marks_survive_refine_and_postprocess():
    body = join_pages_with_marks([(1, "첫 쪽의 조금 긴 문장이 여기에 있습니다"), (2, "둘째 쪽의 문장은 여기에서 시작합니다.")])
    for fn in (refine_plain_content, postprocess_markdown):
        out = fn(body)
        assert MARK.findall(out) == ["1", "2"], fn.__name__
        for ln in out.splitlines():
            if "<!-- p." in ln:
                assert MARK.fullmatch(ln), ln                                   # 다른 글과 한 줄로 합쳐지지 않는다


def test_figure_block_lines_are_not_rewritten():
    block = "> [도해 p.14 — 흐름도] 신용장 거래경로\n> 글자: 개설은행 / 통지은행 매입은행 / 2 L/C 개설 신청\n> ![p14-1](x_images/p14_1.png)"
    text = "앞 문단입니다.\n\n" + block + "\n\n뒤 문단입니다."
    assert block in refine_plain_content(text)
    assert block in postprocess_markdown(text)


def test_page_mark_with_book_page():
    body = join_pages_with_marks([(12, "본문 문장입니다.")], offset=-2)
    assert body.startswith("<!-- p.12 · 책 10쪽 -->")
    assert postprocess_markdown(body).startswith("<!-- p.12 · 책 10쪽 -->")


def test_table_separator_survives_refine():
    t = "| 장·절 | 쪽 |\n|---|---|\n| 제목 | 3 |"
    assert refine_plain_content(t) == t


def test_merged_header_cells_are_left_blank():
    from core.text_cleaner import rows_to_table
    t = rows_to_table([["한국(2025년)", "", "", "품명"], ["8428", "39", "0000", "기타"]])
    assert t.splitlines()[0] == "| 한국(2025년) |   |   | 품명 |"
    assert "열 2" not in t

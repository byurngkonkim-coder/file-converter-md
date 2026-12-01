"""쪽 영역 분류 모듈 (intent 2026-12-01 PDF변환품질개선, 1단계 3번)."""
import sys
from pathlib import Path

import fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import layout_regions as lr


def _page_with_title_and_body():
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((60, 90), "1. Export procedure overview", fontsize=22)
    y = 140
    for _ in range(12):
        page.insert_text((60, y), "The exporter prepares the shipping documents and submits them to the bank.", fontsize=10)
        y += 16
    page.insert_text((290, 820), "12", fontsize=9)
    return doc, page


def test_unavailable_engine_returns_empty_list(monkeypatch):
    monkeypatch.setattr(lr, "_engine", None)
    monkeypatch.setattr(lr, "_failed", True)
    doc, page = _page_with_title_and_body()
    assert lr.is_available() is False
    assert lr.detect(page) == []


def test_detect_returns_regions_in_pdf_coordinates():
    if not lr.is_available():
        pytest.skip("rapid-layout 미설치")
    doc, page = _page_with_title_and_body()
    regions = lr.detect(page)
    assert regions, "영역이 하나도 나오지 않음"
    for r in regions:
        x0, y0, x1, y1 = r.rect
        assert 0 <= x0 < x1 <= 595 + 1 and 0 <= y0 < y1 <= 842 + 1      # 쪽 크기 안(PDF 좌표)
    kinds = {r.kind for r in regions}
    assert kinds & (lr.TITLE_KINDS | {"text"})                          # 제목이나 본문 영역을 찾는다


def test_region_contains():
    r = lr.Region("image", (10, 10, 100, 50), 0.9)
    assert r.contains(50, 30) and not r.contains(5, 30)

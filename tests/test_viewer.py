"""The viewer starts and each of its three views renders from the committed files."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "viewer" / "app.py")


@pytest.fixture
def app():
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert not at.exception
    return at


def test_receipts_view_lists_all_32(app):
    assert app.sidebar.radio[0].value == "Receipts"
    table = app.dataframe[0].value
    assert len(table) == 32
    assert list(table.columns)[:6] == ["Receipt", "Merchant", "Declared as", "System", "Correct", "Match"]
    assert set(table["System"]) <= {"flag", "review", "pass"}


def test_receipts_view_can_be_limited_to_the_28_in_scope(app):
    app.sidebar.radio[1].set_value("28 in scope").run()
    assert not app.exception
    table = app.dataframe[0].value
    assert len(table) == 28
    assert "RCP-020" not in set(table["Receipt"])


def test_receipt_detail_view_shows_any_receipt(app):
    app.sidebar.radio[0].set_value("Receipt detail").run()
    assert not app.exception
    for receipt_id in ("RCP-014", "RCP-022", "RCP-023", "RCP-001"):
        app.sidebar.selectbox[0].set_value(receipt_id).run()
        assert not app.exception
        text = " ".join(m.value for m in app.markdown)
        assert receipt_id in text
    app.sidebar.selectbox[0].set_value("RCP-014").run()
    text = " ".join(m.value for m in app.markdown)
    assert "ALC-03" in text and "Alcohol purchased from a package store" in text
    cells = [str(cell) for frame in app.dataframe for cell in frame.value.to_numpy().ravel()]
    assert "Cooking wine - Marsala 375ml" in cells
    assert any("ALC-03 governs" in cell for cell in cells)  # the trace says why ALC-01 stood down


def test_metrics_view_shows_the_four_configurations(app):
    app.sidebar.radio[0].set_value("Metrics").run()
    assert not app.exception
    configurations = app.dataframe[0].value
    assert list(configurations["Configuration"]) == [
        "Keyword categories, keyword disposition",
        "Keyword categories, policy engine",
        "Model categories, policy engine",
        "Correct categories, policy engine",
    ]
    assert list(configurations["Dispositions correct"]) == ["15 of 28", "18 of 28", "28 of 28", "28 of 28"]


def test_metrics_view_shows_the_experiment(app):
    app.sidebar.radio[0].set_value("Metrics").run()
    assert not app.exception
    text = " ".join(m.value for m in app.markdown)
    assert "Classifier experiment" in text and "Ships: variant A" in text

"""Stage 1: clean the text and translate non-English lines, one model call per receipt."""

import json

from validator.normaliser import clean, normalise


def by_id(receipts, receipt_id):
    return next(r for r in receipts if r.receipt_id == receipt_id)


def translations(*pairs):
    return json.dumps({"lines": [{"line_id": line_id, "text_en": text} for line_id, text in pairs]})


def test_clean():
    assert clean("  ｉＰａｄ   Air \n") == "iPad Air"


def test_english_lines_make_no_model_call(receipts, fake_llm, fake_transport):
    items = normalise(by_id(receipts, "RCP-001"), fake_llm)
    assert not fake_transport.calls
    assert [i.line_id for i in items] == ["RCP-001-L1", "RCP-001-L2", "RCP-001-L3", "RCP-001-L4"]
    assert all(i.description_en == i.description_clean == i.description_raw for i in items)


def test_non_english_lines_translated_in_one_call(receipts, fake_llm, fake_transport):
    fake_transport.content = translations(
        ("RCP-008-L1", "Nicoise salad"),
        ("RCP-008-L2", "Mineral water 50cl"),
        ("RCP-008-L3", "Espresso coffee"),
    )
    items = normalise(by_id(receipts, "RCP-008"), fake_llm)
    assert len(fake_transport.calls) == 1
    assert [i.description_en for i in items] == ["Nicoise salad", "Mineral water 50cl", "Espresso coffee"]
    assert items[0].description_raw == "Salade nicoise" and items[0].language == "fr"


def test_only_the_non_english_lines_are_sent(receipts, fake_llm, fake_transport):
    fake_transport.content = translations(("RCP-004-L3", "Non-alcoholic mojito"))
    items = normalise(by_id(receipts, "RCP-004"), fake_llm)
    sent = json.loads(fake_transport.calls[0]["messages"][-1]["content"])
    assert sent == {"lines": [{"line_id": "RCP-004-L3", "language": "es", "text": "Mojito sin alcohol"}]}
    assert items[2].description_en == "Non-alcoholic mojito"
    assert items[0].description_en == "Beer battered cod & chips"


def test_a_line_the_translator_leaves_out_keeps_its_original_text(receipts, fake_llm, fake_transport):
    fake_transport.content = translations(("RCP-008-L1", "Nicoise salad"), ("RCP-999-L9", "invented"))
    items = normalise(by_id(receipts, "RCP-008"), fake_llm)
    assert [i.description_en for i in items] == ["Nicoise salad", "Eau minerale 50cl", "Cafe expresso"]


def test_translation_that_fails_twice_keeps_the_original_text(receipts, fake_llm, fake_transport):
    fake_transport.content = "not json"
    items = normalise(by_id(receipts, "RCP-008"), fake_llm)
    assert len(fake_transport.calls) == 2
    assert [i.description_en for i in items] == ["Salade nicoise", "Eau minerale 50cl", "Cafe expresso"]


def test_translation_is_cached(receipts, fake_llm, fake_transport):
    fake_transport.content = translations(("RCP-031-L1", "Dry cleaning - 2 shirts"))
    normalise(by_id(receipts, "RCP-031"), fake_llm)
    normalise(by_id(receipts, "RCP-031"), fake_llm)
    assert len(fake_transport.calls) == 1

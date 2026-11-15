from app.services import extraction, scoring
from app.services.normalize import BrandMatcher, domain_of, is_own_domain


def test_domain_and_own():
    assert domain_of("https://www.amazon.in/dp/B0X?x=1") == "amazon.in"
    assert is_own_domain("shop.dhampurgreen.com", "dhampurgreen.com")
    assert not is_own_domain("notdhampurgreen.com", "dhampurgreen.com")


def test_aliases_merge_and_text_safety_net():
    m = BrandMatcher("Dhampur Green", ["Dhampur", "DG", "Dhampur Sugar"], ["Two Brothers"])
    out = extraction.parse_reader_json('noise {"brands":["two brothers","DG","Dhampur Sugar"],'
                                       '"target_recommended":true,"target_sentiment":"POSITIVE"} tail')
    ex = extraction.finalize(out, "...", m)
    assert ex.brands == ["Two Brothers", "Dhampur Green"] and ex.target_position == 2
    assert ex.sentiment == "positive" and ex.target_recommended
    # LLM missed it but the text names us -> still counted
    ex2 = extraction.finalize(extraction.ReaderOutput(brands=["Two Brothers"]), "Try Dhampur too.", m)
    assert "Dhampur Green" in ex2.brands
    # 'DG' must not match inside other words
    assert not m.text_mentions_target("We drove past the DGPS station")


def test_reader_json_rejects_garbage():
    import pytest
    with pytest.raises(ValueError):
        extraction.parse_reader_json("I can't help with that")


def test_scoring():
    F = scoring.AnswerFacts
    facts = [
        F(1, 1, "CAT-01", "category", "openai", True, 2, True, ["A", "T"], ["amazon.in", "t.com"], 1),
        F(2, 1, "CAT-01", "category", "openai", False, None, False, ["A", "B"], [], 0),
        F(3, 2, "BRD-01", "brand", "openai", True, 1, False, ["T"], [], 0),
        F(4, 3, "PRB-01", "problem", "openai", False, None, False, ["A"], [], 0),
    ]
    m = scoring.compute(facts, "T")["openai"]
    assert m["answers"] == 4 and m["mention_rate"] == 50.0
    assert m["unprompted_answers"] == 3 and m["unprompted_mention_rate"] == 33.3
    assert m["avg_position"] == 1.5 and m["share_of_voice"] == 33.3 and m["citation_share"] == 50.0
    assert m["gap_prompts"] == ["PRB-01"]
    assert scoring.alert_for(45, 30, 10) and not scoring.alert_for(35, 30, 10)

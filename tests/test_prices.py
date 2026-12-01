"""The price tables are Anthropic's list prices per million tokens (claude-api pricing table, cached 2026-11-03),
checked 2026-12-01: Claude Opus 5.5 $4 input / $20 output, Claude Haiku 5.5 $0.10 / $0.50 for prompts up to 100K tokens
and $0.50 / $2.50 above. The spending limits are counted at these prices. The digest and opening tables said Opus
$5 / $25 until 2026-12-01."""
import pytest

from solicitations import digest, opening, run, subject
from solicitations.config import CONFIG


def test_post_prices():
    assert digest.PRICE_PER_MTOK == {"claude-opus-5-5": (4.0, 20.0)}
    assert opening.PRICE_PER_MTOK == {"claude-opus-5-5": (4.0, 20.0)}
    assert subject.PRICE_PER_MTOK == {"claude-haiku-5-5": (0.1, 0.5)}
    for stage, mod in (("digest", digest), ("opening", opening), ("subject", subject)):
        assert CONFIG[stage]["model"] in mod.PRICE_PER_MTOK


def test_extraction_prices_from_federal_ja():
    # the per-notice reading (run.py) is priced by federal_ja.analysis.llm, the pinned federal-ja-documents
    assert run.llm.PRICES_PER_M["claude-haiku-5-5"] == (0.10, 0.50)
    assert run.llm.LONG_PRICES_PER_M["claude-haiku-5-5"] == (0.50, 2.50) and run.llm.LONG_PROMPT_TOKENS == 100_000
    assert run.llm.BATCH_PRICE_MULT == 0.5          # the Message Batches API bills every token at half price
    assert CONFIG["extraction"]["model"] in run.llm.PRICES_PER_M


def test_a_digest_model_with_no_price_writes_no_post(monkeypatch, tmp_path, capsys):
    from test_spend_limits import _digest
    _digest(tmp_path, monkeypatch)
    monkeypatch.setattr(digest, "MODEL", "claude-new-model")
    assert digest.main(["publish", "--max-usd", "2"], client=None) == 1
    assert "no price for claude-new-model" in capsys.readouterr().err
    assert not (tmp_path / "posts").exists()

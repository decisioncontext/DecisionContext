from app.core.wording import first_sentence, plain_text


def test_plain_text_keeps_link_text_and_snake_case():
    assert plain_text("Use **Stripe**, see [the guide](https://x.y/a_b). Set `RETRY_MAX` _now_.") == (
        "Use Stripe, see the guide. Set RETRY_MAX now."
    )
    assert first_sentence("# Title\n\nKeep snake_case_name.") == "Keep snake_case_name."

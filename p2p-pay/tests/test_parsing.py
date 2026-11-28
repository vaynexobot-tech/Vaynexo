from p2p_pay.parsing import parse_bank_message, parse_card_last4


def test_parse_amount():
    assert parse_bank_message("Kirim: 50 034.00 UZS karta ***1234") == 50034
    assert parse_bank_message("Oddiy xabar") is None


def test_card_last4():
    assert parse_card_last4("karta ***1234") == "1234"

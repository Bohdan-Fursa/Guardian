import logging

log = logging.getLogger(__name__)


class PaymentError(Exception):
    pass


def charge(card_token: str, amount: int) -> str:
    if amount <= 0:
        raise PaymentError("amount must be positive")
    if not card_token.startswith("tok_"):
        raise PaymentError("invalid card token")
    receipt = f"rcpt_{card_token[4:]}_{amount}"
    log.info("charged %s", receipt)
    return receipt

"""Charging a card through the payment provider."""


def charge(gateway, card, amount):
    """gateway.charge() returns a payment ID, or raises TimeoutError when the provider doesn't answer."""
    return gateway.charge(card, amount)

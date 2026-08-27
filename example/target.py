"""The worked example's target: a tiny billing module with two rules worth
guarding and one everybody forgets. Modelled on real defects -- a delivery
fee whose every test compared the constant against itself, and a quantity
a fuzz once proved was never exercised."""

DELIVERY_FEE_CENTS = 550


def line_total(price_cents, qty):
    return price_cents * qty


def order_total(lines, delivery):
    total = sum(line_total(p, q) for p, q in lines)
    if delivery:
        total += DELIVERY_FEE_CENTS
    return total

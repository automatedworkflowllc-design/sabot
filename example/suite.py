"""The example's suite -- deliberately GOOD, so the walkthrough shows sabot
agreeing with a suite that earns it. Note the fee test asserts the LITERAL
550: a test that read target.DELIVERY_FEE_CENTS would move with the constant
and could never catch it changing, which is the exact self-comparison defect
this example is modelled on."""
import target

bad = []

if target.line_total(1200, 3) != 3600:
    bad.append("test_quantity_multiplies")

if target.order_total([(1200, 1)], delivery=True) != 1200 + 550:
    bad.append("test_delivery_fee_is_550")

if target.order_total([(1200, 1), (350, 2)], delivery=False) != 1900:
    bad.append("test_pickup_has_no_fee")

for b in bad:
    print("FAILED " + b)
print("%d passed" % (3 - len(bad)))
raise SystemExit(1 if bad else 0)

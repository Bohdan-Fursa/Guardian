import unittest

from shop.payments import PaymentError, charge


class ChargeTest(unittest.TestCase):
    def test_receipt_contains_amount(self):
        self.assertEqual(charge("tok_9", 50), "rcpt_9_50")

    def test_rejects_invalid_token(self):
        with self.assertRaises(PaymentError):
            charge("bad", 50)

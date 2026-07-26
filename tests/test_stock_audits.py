import unittest
from types import SimpleNamespace

from fastapi import HTTPException

from app.models.stock_audit import StockAuditMode
from app.routers.stock_audits import apply_audit_to_batch, effective_audit_quantity


class StockAuditTests(unittest.TestCase):
    def test_decrease_updates_stock_out_and_remaining(self):
        batch = SimpleNamespace(stock_in=25, stock_out=5, stock_remaining=20)

        before, after = apply_audit_to_batch(batch, 4, StockAuditMode.decrease)

        self.assertEqual((before, after), (20, 16))
        self.assertEqual((batch.stock_in, batch.stock_out, batch.stock_remaining), (25, 9, 16))

    def test_decrease_below_zero_is_rejected_without_mutation(self):
        batch = SimpleNamespace(stock_in=25, stock_out=20, stock_remaining=5)

        with self.assertRaises(HTTPException):
            apply_audit_to_batch(batch, 6, StockAuditMode.decrease)

        self.assertEqual((batch.stock_in, batch.stock_out, batch.stock_remaining), (25, 20, 5))

    def test_box_quantity_uses_batch_packaging(self):
        batch = SimpleNamespace(units_per_box=3, items_per_unit=10)

        self.assertEqual(effective_audit_quantity(batch, 2, "Box"), 60)
        self.assertEqual(effective_audit_quantity(batch, 2, "Tablet"), 2)


if __name__ == "__main__":
    unittest.main()

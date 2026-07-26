import unittest

from app.core.permissions import api_permission_requirement


class StockAuditPermissionTests(unittest.TestCase):
    def test_audit_product_lookup_uses_audit_add_permission(self):
        self.assertEqual(
            api_permission_requirement("/api/stock-audits/products", "GET"),
            (("audit_batch",), "add"),
        )

    def test_audit_batch_lookup_uses_audit_add_permission(self):
        self.assertEqual(
            api_permission_requirement("/api/stock-audits/batches", "GET"),
            (("audit_batch",), "add"),
        )


if __name__ == "__main__":
    unittest.main()

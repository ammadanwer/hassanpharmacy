import unittest
from datetime import date, time

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.permissions import api_permission_requirement
from app.db.session import Base
from app.models.sale import Sale, SaleStatus
from app.models.sale_item import SaleItem
from app.routers.sales import apply_sale_filters, sales_summary


class SalesHistoryTests(unittest.TestCase):
    def test_customer_search_matches_partial_names_and_summary_filters(self):
        engine = create_engine("sqlite+pysqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            for index, (name, amount) in enumerate((("Aisha Khan", 100), ("Aisha Ali", 200), ("Omar Khan", 300)), 1):
                sale = Sale(invoice_number=f"INV-{index}", customer_name=name, user_id=1,
                            date=date(2026, 11, 30), time=time(10), total_amount=amount,
                            total_payable=amount, paid=amount, due=0, status=SaleStatus.paid)
                sale.items.append(SaleItem(item_type="custom", product_name="Consultation", batch_no="Custom",
                                           qt_in_box=0, qt_in_units=1, total_qty=1, cost_price=0,
                                           rate=amount, amount=amount, payable_amount=amount))
                db.add(sale)
            db.commit()
            matches = apply_sale_filters(db.query(Sale), query_text="  AISHA  ").all()
            self.assertEqual({sale.customer_name for sale in matches}, {"Aisha Khan", "Aisha Ali"})
            summary = sales_summary(db=db, current_user=object(), date_from=None, date_to=None,
                                    time_from=None, time_to=None, query_text="aisha", invoice=None, status=None)
            self.assertEqual(summary.gross_sales, 300)
            self.assertEqual(apply_sale_filters(db.query(Sale), query_text="INV-3").count(), 1)
            self.assertEqual(apply_sale_filters(db.query(Sale), query_text="consultation").count(), 3)
            self.assertEqual(apply_sale_filters(db.query(Sale), query_text="aisha", date_from=date(2026, 12, 1)).count(), 0)
            self.assertEqual(apply_sale_filters(db.query(Sale), query_text="nobody").count(), 0)

    def test_duplicate_can_read_batch_details_but_cannot_modify_batches(self):
        self.assertEqual(api_permission_requirement("/api/batches/42", "GET"), (("batch", "new_sale"), "view"))
        self.assertEqual(api_permission_requirement("/api/batches/42", "PUT"), (("batch",), "edit"))
        self.assertEqual(api_permission_requirement("/api/batches/42", "DELETE"), (("batch",), "delete"))
        self.assertEqual(api_permission_requirement("/api/batches", "GET"), (("batch",), "view"))
        self.assertEqual(api_permission_requirement("/api/sales", "POST"), (("new_sale",), "add"))


if __name__ == "__main__":
    unittest.main()

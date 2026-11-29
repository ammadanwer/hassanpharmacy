import unittest
from datetime import date, time

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.permissions import api_permission_requirement
from app.db.session import Base
from app.models.sale import Sale, SaleStatus
from app.models.sale_item import SaleItem
from app.routers.sales import apply_sale_filters, list_sales, sales_summary


class SalesHistoryTests(unittest.TestCase):
    def test_customer_and_medicine_search_are_paged_by_date_time_then_id(self):
        engine = create_engine("sqlite+pysqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            # Invoice numbers intentionally disagree with chronological order.
            fixtures = [
                ("999999", date(2025, 1, 1), time(23, 0)),
                ("3", date(2026, 11, 30), time(9, 0)),
                ("2", date(2026, 11, 30), time(10, 0)),
                ("1", date(2026, 11, 30), time(10, 0)),
            ]
            for invoice, sale_date, sale_time in fixtures:
                sale = Sale(invoice_number=invoice, customer_name="Aisha Khan", user_id=1,
                            date=sale_date, time=sale_time, total_amount=100,
                            total_payable=100, paid=100, due=0, status=SaleStatus.paid)
                sale.items.append(SaleItem(item_type="custom", product_name="Medicine Search Test", batch_no="Custom",
                                           qt_in_box=0, qt_in_units=1, total_qty=1, cost_price=0,
                                           rate=100, amount=100, payable_amount=100))
                db.add(sale)
            db.commit()
            filters = dict(db=db, current_user=object(), date_from=None, date_to=None,
                           time_from=None, time_to=None, invoice=None, status=None, paged=True)
            for term in ("aisha", "medicine search"):
                with self.subTest(term=term):
                    first = list_sales(**filters, query_text=term, skip=0, limit=2)
                    second = list_sales(**filters, query_text=term, skip=2, limit=2)
                    self.assertEqual(first.total, 4)
                    self.assertEqual([sale.invoice_number for sale in first.items], ["1", "2"])
                    self.assertEqual([sale.invoice_number for sale in second.items], ["3", "999999"])
                    summary = sales_summary(**{key: value for key, value in filters.items() if key != "paged"}, query_text=term)
                    self.assertEqual(summary.gross_sales, 400)
            dated = list_sales(**{**filters, "date_from": date(2026, 11, 30), "date_to": date(2026, 11, 30)},
                               query_text=None, skip=0, limit=50)
            self.assertEqual(dated.total, 3)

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

import unittest
from datetime import date, time

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.session import Base
from app.models import return_
from app.models.batch import Batch, BatchStatus
from app.models.product import Product, ProductType
from app.models.sale import Sale, SaleStatus
from app.models.sale_item import SaleItem
from app.routers.sales import sales_summary

Return = return_.Return


class SalesSummaryReturnTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)

    def tearDown(self):
        self.engine.dispose()

    def test_returns_reduce_net_sales_remaining_cost_and_revenue(self):
        with Session(self.engine) as db:
            product = Product(
                name="Return Summary Test",
                type=ProductType.medical,
                status="active",
                local_visible=True,
            )
            batch = Batch(
                product=product,
                batch_no="RETURN-SUMMARY",
                stock_in=20,
                stock_out=10,
                stock_remaining=10,
                cost_price=4,
                sell_price=10,
                status=BatchStatus.active,
            )
            local_sale = Sale(
                invoice_number="RETURN-SUMMARY-LOCAL",
                user_id=1,
                date=date(2026, 8, 21),
                time=time(10, 0),
                total_amount=100,
                discount_amount=10,
                total_payable=90,
                paid=90,
                due=0,
                status=SaleStatus.partial,
            )
            local_sale.items.append(SaleItem(
                product=product,
                batch=batch,
                product_name=product.name,
                batch_no=batch.batch_no,
                item_type="product",
                qt_in_box=0,
                qt_in_units=10,
                total_qty=10,
                cost_price=4,
                rate=10,
                amount=100,
                discount_amount=10,
                payable_amount=90,
            ))
            local_sale.returns.append(Return(
                batch=batch,
                qty_sold=10,
                qty_returned=4,
                rate=9,
                amount=36,
                date=date(2026, 8, 21),
            ))
            reference_sale = Sale(
                invoice_number="RETURN-SUMMARY-REFERENCE",
                user_id=1,
                date=date(2026, 8, 21),
                time=time(11, 0),
                total_amount=70,
                discount_amount=10,
                total_payable=60,
                paid=60,
                due=0,
                status=SaleStatus.partial,
                reference_cost_amount=60,
                reference_original_total_amount=100,
                reference_original_discount_amount=10,
                reference_original_total_payable=90,
                reference_original_paid=90,
                reference_return_amount=30,
            )
            reference_sale.returns.append(Return(
                batch=batch,
                qty_sold=10,
                qty_returned=2,
                rate=10,
                amount=20,
                date=date(2026, 8, 21),
            ))
            db.add_all([local_sale, reference_sale])
            db.commit()

            summary = sales_summary(
                db=db,
                current_user=object(),
                date_from=None,
                date_to=None,
                time_from=None,
                time_to=None,
                query_text=None,
                invoice=None,
                status=None,
            )

        self.assertEqual(summary.gross_sales, 200)
        self.assertEqual(summary.total_discount, 20)
        self.assertEqual(summary.sales_returns, 86)
        self.assertEqual(summary.net_sales, 94)
        self.assertEqual(summary.total_cost, 64)
        self.assertEqual(summary.net_revenue, 30)

    def test_duplicate_batch_lines_only_consume_returned_quantity_once(self):
        with Session(self.engine) as db:
            product = Product(
                name="Duplicate Batch Return Test",
                type=ProductType.medical,
                status="active",
                local_visible=True,
            )
            batch = Batch(
                product=product,
                batch_no="RETURN-DUPLICATE",
                stock_in=10,
                stock_out=5,
                stock_remaining=5,
                cost_price=4,
                sell_price=10,
                status=BatchStatus.active,
            )
            sale = Sale(
                invoice_number="RETURN-SUMMARY-DUPLICATE",
                user_id=1,
                date=date(2026, 8, 21),
                time=time(12, 0),
                total_amount=50,
                discount_amount=0,
                total_payable=50,
                paid=50,
                due=0,
                status=SaleStatus.partial,
            )
            for quantity, amount in ((2, 20), (3, 30)):
                sale.items.append(SaleItem(
                    product=product,
                    batch=batch,
                    product_name=product.name,
                    batch_no=batch.batch_no,
                    item_type="product",
                    qt_in_box=0,
                    qt_in_units=quantity,
                    total_qty=quantity,
                    cost_price=4,
                    rate=10,
                    amount=amount,
                    discount_amount=0,
                    payable_amount=amount,
                ))
            sale.returns.append(Return(
                batch=batch,
                qty_sold=5,
                qty_returned=4,
                rate=10,
                amount=40,
                date=date(2026, 8, 21),
            ))
            db.add(sale)
            db.commit()

            summary = sales_summary(
                db=db,
                current_user=object(),
                date_from=None,
                date_to=None,
                time_from=None,
                time_to=None,
                query_text=None,
                invoice=None,
                status=None,
            )

        self.assertEqual(summary.sales_returns, 40)
        self.assertEqual(summary.net_sales, 10)
        self.assertEqual(summary.total_cost, 4)
        self.assertEqual(summary.net_revenue, 6)


if __name__ == "__main__":
    unittest.main()

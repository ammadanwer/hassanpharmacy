import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.session import Base
from app.models.batch import Batch, BatchStatus
from app.models.product import Product, ProductType
from app.routers.dashboard import dashboard_summary


class DashboardInventoryValueTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)

    def tearDown(self):
        self.engine.dispose()

    def test_inventory_cost_and_profit_only_value_remaining_stock(self):
        with Session(self.engine) as db:
            product = Product(
                name="Inventory Value Test",
                type=ProductType.medical,
                status="active",
                local_visible=True,
            )
            db.add(product)
            db.flush()
            db.add_all(
                [
                    Batch(
                        product_id=product.id,
                        batch_no="VALUE-EXPLICIT",
                        stock_in=100,
                        stock_out=20,
                        stock_remaining=80,
                        cost_price=9,
                        total_cost=1000,
                        sell_price=15,
                        status=BatchStatus.active,
                    ),
                    Batch(
                        product_id=product.id,
                        batch_no="VALUE-FALLBACK",
                        stock_in=40,
                        stock_out=30,
                        stock_remaining=10,
                        cost_price=8,
                        total_cost=None,
                        sell_price=12,
                        status=BatchStatus.active,
                    ),
                    Batch(
                        product_id=product.id,
                        batch_no="VALUE-SOLD-OUT",
                        stock_in=25,
                        stock_out=25,
                        stock_remaining=0,
                        cost_price=5,
                        total_cost=125,
                        sell_price=7,
                        status=BatchStatus.active,
                    ),
                ]
            )
            db.commit()

            summary = dashboard_summary(db=db, current_user=object(), report_month=None)

        self.assertEqual(summary.total_cost, 880.0)
        self.assertEqual(summary.total_expected_profit, 440.0)

    def test_sale_stock_reduction_lowers_inventory_cost_and_expected_profit(self):
        with Session(self.engine) as db:
            product = Product(
                name="Sale Reduction Test",
                type=ProductType.medical,
                status="active",
                local_visible=True,
            )
            batch = Batch(
                product=product,
                batch_no="VALUE-SALE",
                stock_in=100,
                stock_out=0,
                stock_remaining=100,
                cost_price=10,
                total_cost=1000,
                sell_price=15,
                status=BatchStatus.active,
            )
            db.add(batch)
            db.commit()

            before_sale = dashboard_summary(db=db, current_user=object(), report_month=None)

            batch.stock_out = 20
            batch.stock_remaining = 80
            db.commit()
            after_sale = dashboard_summary(db=db, current_user=object(), report_month=None)

        self.assertEqual(before_sale.total_cost, 1000.0)
        self.assertEqual(after_sale.total_cost, 800.0)
        self.assertEqual(before_sale.total_expected_profit, 500.0)
        self.assertEqual(after_sale.total_expected_profit, 400.0)


if __name__ == "__main__":
    unittest.main()

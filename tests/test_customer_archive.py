import unittest
from datetime import date, time
from types import SimpleNamespace

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.permissions import can_access_api
from app.db.schema_sync import CUSTOMER_COLUMNS, add_missing_columns
from app.db.session import Base
from app.models.customer import Customer
from app.models.sale import Sale, SaleStatus
from app.routers.customers import customer_history, list_customers, update_customer
from app.routers.sales import attach_customer_due
from app.schemas.customer import CustomerUpdate


class CustomerArchiveTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.addCleanup(self.db.close)
        self.customer = Customer(name="Archive Test", phone="03001234567", due_amount=60)
        self.db.add(self.customer)
        self.db.flush()
        self.sale = Sale(invoice_number="ARCHIVE-TEST", customer_id=self.customer.id,
                         customer_name=self.customer.name, customer_phone=self.customer.phone,
                         user_id=1, date=date(2026, 12, 4), time=time(10),
                         total_amount=100, total_payable=100, paid=40, due=60, status=SaleStatus.partial)
        self.db.add(self.sale)
        self.db.commit()

    def update(self, **fields):
        return update_customer(self.customer.id, CustomerUpdate(**fields), self.db, object())

    def listing(self, archived=False, q=None, skip=0, limit=50):
        return list_customers(self.db, object(), q=q, skip=skip, limit=limit, paged=True, archived=archived)

    def test_archive_restore_preserves_invoice_and_balance(self):
        original_sale = {column.name: getattr(self.sale, column.name) for column in Sale.__table__.columns}
        for archived in (True, True, False, False):
            with self.subTest(archived=archived):
                self.update(is_archived=archived)
                self.assertEqual(self.listing(archived).total, 1)
                self.assertEqual(self.listing(not archived).total, 0)
                history = customer_history(self.customer.id, self.db, object())
                self.assertEqual([sale.id for sale in history["sales"]], [self.sale.id])
                self.assertEqual(history["total_purchases"], 100)
                self.assertEqual(history["total_paid"], 40)
                self.assertEqual(history["total_due"], 60)
                self.assertEqual(self.customer.due_amount, 60)
                self.db.refresh(self.sale)
                self.assertEqual({column.name: getattr(self.sale, column.name) for column in Sale.__table__.columns}, original_sale)

    def test_archived_search_pagination_and_profile_edit(self):
        self.update(is_archived=True)
        self.db.add(Customer(name="Archive Other", is_archived=True))
        self.db.add(Customer(name="Archive Active"))
        self.db.commit()
        first = self.listing(True, "archive", limit=1)
        second = self.listing(True, "archive", skip=1, limit=1)
        self.assertEqual(first.total, 2)
        self.assertEqual(second.total, 2)
        self.assertNotEqual(first.items[0].id, second.items[0].id)
        self.assertEqual(self.listing(False, "archive").total, 1)
        self.assertEqual(self.listing(True, "03001234567").total, 1)
        self.update(name="Corrected Name")
        self.assertTrue(self.customer.is_archived)
        self.assertEqual(self.sale.customer_name, "Archive Test")

    def test_new_sale_keeps_archived_customer_link_and_dues(self):
        self.update(is_archived=True)
        for customer_id in (self.customer.id, None):
            matched = attach_customer_due(self.db, SimpleNamespace(
                customer_id=customer_id, customer_name=self.customer.name, customer_phone=self.customer.phone), 10)
            self.assertEqual(matched, self.customer.id)
        self.db.commit()
        self.assertEqual(self.db.query(Customer).count(), 1)
        self.assertEqual(self.customer.due_amount, 80)
        self.assertTrue(self.customer.is_archived)

    def test_archive_requires_edit_permission(self):
        user = SimpleNamespace(role=SimpleNamespace(value="staff"), permissions={"sales_history": {"view": True}})
        self.assertTrue(can_access_api(user, "/api/customers", "GET"))
        self.assertFalse(can_access_api(user, "/api/customers/1", "PUT"))
        user.permissions["sales_history"]["edit"] = True
        self.assertTrue(can_access_api(user, "/api/customers/1", "PUT"))

    def test_schema_upgrade_preserves_existing_customers_and_is_repeatable(self):
        engine = create_engine("sqlite+pysqlite:///:memory:")
        self.addCleanup(engine.dispose)
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, due_amount NUMERIC)"))
            connection.execute(text("INSERT INTO customers VALUES (1, 'Existing', 60)"))
        add_missing_columns(engine, "customers", CUSTOMER_COLUMNS)
        add_missing_columns(engine, "customers", CUSTOMER_COLUMNS)
        with engine.connect() as connection:
            self.assertEqual(tuple(connection.execute(text("SELECT id, name, due_amount, is_archived FROM customers")).one()), (1, "Existing", 60, 0))


if __name__ == "__main__":
    unittest.main()

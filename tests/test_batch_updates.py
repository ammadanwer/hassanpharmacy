import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timezone
from threading import Event

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from app.db.session import Base
from app.models.batch import Batch, BatchStatus
from app.models.product import Product
from app.models.stock_audit import StockAuditMode
from app.models.user import User, UserRole
from app.routers.batches import update_batch
from app.routers.stock_audits import create_stock_audit, create_stock_audits_bulk, delete_stock_audit, update_stock_audit
from app.schemas.batch import BatchUpdate
from app.schemas.stock_audit import StockAuditCreate, StockAuditUpdate


class BatchUpdateTests(unittest.TestCase):
    def setUp(self):
        # An explicit test URL can exercise real row locks in a disposable schema.
        url = os.getenv("BATCH_TEST_DATABASE_URL", "sqlite+pysqlite:///:memory:")
        self.engine = create_engine(url)
        self.addCleanup(self.engine.dispose)
        if self.engine.dialect.name == "postgresql":
            schema = "batch_test_" + uuid.uuid4().hex
            with self.engine.begin() as conn:
                conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            self.engine = self.engine.execution_options(schema_translate_map={None: schema})
            def cleanup_schema():
                with self.engine.begin() as conn:
                    conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            self.addCleanup(cleanup_schema)
        else:
            event.listen(self.engine, "connect", lambda conn, _: conn.create_function("greatest", -1, max))
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as db:
            self.user = User(name="Batch test", role=UserRole.admin, hashed_password="test-only")
            product = Product(name="Batch concurrency test", local_visible=True)
            batch = Batch(product=product, batch_no="BATCH-EDIT-TEST", stock_in=10, stock_out=10,
                          stock_remaining=0, cost_price=2, sell_price=3, status=BatchStatus.active)
            db.add_all([self.user, batch])
            db.commit()
            self.batch_id, self.product_id = batch.id, product.id
            self.original_version = batch.updated_at
            db.refresh(self.user)
            db.expunge(self.user)

    def restock(self):
        with Session(self.engine) as db:
            return create_stock_audit(StockAuditCreate(product_id=self.product_id, batch_id=self.batch_id,
                                      quantity_adjusted=10, adjustment_type=StockAuditMode.increase), db, self.user)

    def test_legacy_snapshot_cannot_zero_restocked_batch(self):
        self.restock()
        with Session(self.engine) as db:
            with self.assertRaises(HTTPException) as error:
                update_batch(self.batch_id, BatchUpdate(stock_in=10, stock_out=10, stock_remaining=0, sell_price=4), db, self.user)
            self.assertEqual(error.exception.status_code, 409)
            db.rollback()
            batch = db.get(Batch, self.batch_id)
            self.assertEqual((batch.stock_in, batch.stock_out, batch.stock_remaining, batch.sell_price), (20, 10, 10, 3))

    def test_stale_version_rejects_both_price_and_stock_edits(self):
        self.restock()
        for changes in ({"sell_price": 4}, {"stock_in": 10}):
            with self.subTest(changes=changes), Session(self.engine) as db:
                with self.assertRaises(HTTPException) as error:
                    update_batch(self.batch_id, BatchUpdate(expected_updated_at=self.original_version, **changes), db, self.user)
                self.assertEqual(error.exception.status_code, 409)
                db.rollback()
                self.assertEqual(db.get(Batch, self.batch_id).stock_remaining, 10)

    def test_metadata_only_request_preserves_current_stock(self):
        self.restock()
        with Session(self.engine) as db:
            batch = update_batch(self.batch_id, BatchUpdate(sell_price=4, shelf_id=None), db, self.user)
            self.assertEqual((batch.stock_in, batch.stock_out, batch.stock_remaining), (20, 10, 10))
            self.assertEqual(batch.sell_price, 4)

    def test_stock_change_requires_version_and_uses_current_stock_out(self):
        self.restock()
        with Session(self.engine) as db:
            with self.assertRaises(HTTPException) as error:
                update_batch(self.batch_id, BatchUpdate(stock_in=30), db, self.user)
            self.assertEqual(error.exception.status_code, 409)
            db.rollback()
            version = db.get(Batch, self.batch_id).updated_at.replace(tzinfo=timezone.utc)
            batch = update_batch(self.batch_id, BatchUpdate(stock_in=30, expected_updated_at=version), db, self.user)
            self.assertEqual((batch.stock_in, batch.stock_out, batch.stock_remaining), (30, 10, 20))

    def test_total_stock_cannot_be_below_consumed_stock(self):
        with Session(self.engine) as db:
            with self.assertRaises(HTTPException) as error:
                update_batch(self.batch_id, BatchUpdate(stock_in=9, expected_updated_at=self.original_version), db, self.user)
            self.assertEqual(error.exception.status_code, 400)
            db.rollback()
            self.assertEqual(db.get(Batch, self.batch_id).stock_in, 10)
        for value in (-1, None, 1.5):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                BatchUpdate(stock_in=value)

    def test_status_only_restore_still_preserves_stock(self):
        self.restock()
        with Session(self.engine) as db:
            batch = update_batch(self.batch_id, BatchUpdate(status=BatchStatus.active), db, self.user)
            self.assertEqual((batch.stock_in, batch.stock_out, batch.stock_remaining), (20, 10, 10))

    def test_bulk_audits_on_same_batch_and_edit_delete_reversal(self):
        with Session(self.engine) as db:
            audits = create_stock_audits_bulk([
                StockAuditCreate(product_id=self.product_id, batch_id=self.batch_id,
                                quantity_adjusted=quantity, adjustment_type=StockAuditMode.increase)
                for quantity in (2, 3)
            ], db, self.user)
            self.assertEqual(db.get(Batch, self.batch_id).stock_remaining, 5)
            update_stock_audit(audits[0].id, StockAuditUpdate(quantity_adjusted=4), db, self.user)
            self.assertEqual(db.get(Batch, self.batch_id).stock_remaining, 7)
            delete_stock_audit(audits[1].id, db, self.user)
            self.assertEqual(db.get(Batch, self.batch_id).stock_remaining, 4)

    def test_edit_waits_for_restock_commit_then_rejects_stale_version(self):
        if self.engine.dialect.name != "postgresql":
            self.skipTest("Requires BATCH_TEST_DATABASE_URL pointing to a disposable PostgreSQL database")
        started = Event()
        finished = Event()
        def edit():
            with Session(self.engine) as db:
                started.set()
                try:
                    update_batch(self.batch_id, BatchUpdate(stock_in=10, expected_updated_at=self.original_version), db, self.user)
                except HTTPException as error:
                    return error.status_code
                finally:
                    finished.set()
        with ThreadPoolExecutor(max_workers=1) as pool, Session(self.engine) as db:
            batch = db.query(Batch).filter(Batch.id == self.batch_id).with_for_update().one()
            batch.stock_in, batch.stock_remaining = 20, 10
            db.flush()
            task = pool.submit(edit)
            self.assertTrue(started.wait(2))
            self.assertFalse(finished.wait(0.2), "Edit bypassed the stock row lock")
            db.commit()
            self.assertEqual(task.result(timeout=5), 409)
        with Session(self.engine) as db:
            self.assertEqual(db.get(Batch, self.batch_id).stock_remaining, 10)

    def test_audit_waits_for_concurrent_edit_and_uses_latest_stock(self):
        if self.engine.dialect.name != "postgresql":
            self.skipTest("Requires BATCH_TEST_DATABASE_URL pointing to a disposable PostgreSQL database")
        started, finished = Event(), Event()
        def decrease():
            with Session(self.engine) as db:
                started.set()
                try:
                    audit = create_stock_audit(StockAuditCreate(product_id=self.product_id, batch_id=self.batch_id,
                                              quantity_adjusted=1, adjustment_type=StockAuditMode.decrease), db, self.user)
                    return float(audit.quantity_before), float(audit.quantity_after)
                finally:
                    finished.set()
        with ThreadPoolExecutor(max_workers=1) as pool, Session(self.engine) as db:
            batch = db.query(Batch).filter(Batch.id == self.batch_id).with_for_update().one()
            batch.stock_in, batch.stock_remaining = 20, 10
            db.flush()
            task = pool.submit(decrease)
            self.assertTrue(started.wait(2))
            self.assertFalse(finished.wait(0.2), "Stock audit bypassed the batch row lock")
            db.commit()
            self.assertEqual(task.result(timeout=5), (10, 9))
        with Session(self.engine) as db:
            batch = db.get(Batch, self.batch_id)
            self.assertEqual((batch.stock_in, batch.stock_out, batch.stock_remaining), (20, 11, 9))


if __name__ == "__main__":
    unittest.main()

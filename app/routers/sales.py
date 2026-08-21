from datetime import date, time
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Numeric, and_, case, cast, func, or_
from sqlalchemy.orm import Session, selectinload

from app.core.reference_stock import adjust_reference_product_stock
from app.core.security import CurrentUser, verify_password
from app.db.session import get_db
from app.models.batch import Batch, BatchStatus
from app.models.customer import Customer
from app.models.pharmacy_profile import PharmacyProfile
from app.models.product import Product
from app.models.reference_product_sale import ReferenceProductSale
from app.models.reference_product_sale_invoice import ReferenceProductSaleInvoice
from app.models.sale import PaymentMethod, Sale, SaleStatus
from app.models.sale_item import SaleItem
from app.models.shelf import Shelf
from app.schemas.sale import (
    PagedProductSaleInvoiceHistoryResponse,
    PagedProductSalesHistoryResponse,
    PagedReturnSaleSearchResponse,
    PagedSalesResponse,
    ProductSaleInvoiceHistoryRow,
    ProductSalesHistoryRow,
    ReturnSaleSearchRow,
    ReturnableSaleResponse,
    SaleCreate,
    SaleResponse,
    SaleSearchBatchResponse,
    SalesSummaryResponse,
    SaleUpdate,
)

router = APIRouter()

def invoice_order_expression():
    return cast(func.nullif(func.regexp_replace(Sale.invoice_number, r"\D", "", "g"), ""), Numeric)


def sale_item_payable(amount: float, discount_amount: Optional[float], discount_percent: Optional[float]) -> float:
    amount_value = float(amount or 0)
    if discount_amount is not None:
        discount_value = float(discount_amount or 0)
    elif discount_percent is not None:
        discount_value = amount_value * (float(discount_percent or 0) / 100)
    else:
        discount_value = 0
    return max(0, amount_value - discount_value)


def retained_sale_overpayment(paid: float, total_payable: float, change_returned: Optional[float]) -> float:
    paid_value = float(paid or 0)
    payable_value = float(total_payable or 0)
    returned_value = max(0, float(change_returned or 0))
    return max(0, paid_value - payable_value - returned_value)


def sale_return_amount(sale: Sale) -> float:
    return max(0.0, sale.total_return_amount)


def original_sale_amount(sale: Sale) -> float:
    value = sale.reference_original_total_amount
    return float(value if value is not None else sale.total_amount or 0)


def original_sale_discount(sale: Sale) -> float:
    value = sale.reference_original_discount_amount
    return float(value if value is not None else sale.discount_amount or 0)


def original_sale_payable(sale: Sale) -> float:
    value = sale.reference_original_total_payable
    return float(value if value is not None else sale.total_payable or 0)


def original_sale_paid(sale: Sale) -> float:
    value = sale.reference_original_paid
    return float(value if value is not None else sale.paid or 0)


def original_sale_change_returned(sale: Sale) -> float:
    value = sale.reference_original_change_returned
    return float(value if value is not None else sale.change_returned or 0)


def remaining_sale_cost(sale: Sale) -> float:
    if sale.reference_cost_amount is not None:
        original_cost = max(0.0, float(sale.reference_cost_amount or 0))
        current_payable = max(0.0, float(sale.total_payable or 0))
        local_return_amount = max(0.0, sale.local_return_amount)
        if current_payable <= 0:
            return 0.0 if local_return_amount > 0 else original_cost
        return original_cost * max(0.0, 1 - (local_return_amount / current_payable))

    returned_by_batch: dict[int, float] = {}
    for item in sale.items:
        if item.batch_id is not None:
            returned_by_batch[item.batch_id] = returned_by_batch.get(item.batch_id, 0.0) + max(
                0.0,
                float(item.reference_qty_returned or 0),
            )
    for return_row in sale.returns:
        returned_by_batch[return_row.batch_id] = returned_by_batch.get(return_row.batch_id, 0.0) + max(
            0.0,
            float(return_row.qty_returned or 0),
        )

    total_cost = 0.0
    for item in sorted(sale.items, key=lambda row: row.id or 0):
        quantity = max(0.0, float(item.total_qty or 0))
        returned_quantity = 0.0
        if item.batch_id is not None:
            returned_quantity = min(quantity, returned_by_batch.get(item.batch_id, 0.0))
            returned_by_batch[item.batch_id] = max(
                0.0,
                returned_by_batch.get(item.batch_id, 0.0) - returned_quantity,
            )
        total_cost += max(0.0, quantity - returned_quantity) * max(0.0, float(item.cost_price or 0))
    return total_cost


def literal_contains_pattern(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@router.get("/api/sale-search", response_model=list[SaleSearchBatchResponse])
def sale_search(
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
    q: str = Query(default="", min_length=1),
    limit: int = Query(default=20, ge=1, le=50),
):
    search_text = q.strip()
    search = f"%{search_text}%"
    rows = (
        db.query(
            Batch.id,
            Batch.product_id,
            func.coalesce(Batch.reference_product_name, Product.name).label("product_name"),
            Product.barcode.label("product_barcode"),
            Batch.batch_no,
            Batch.barcode,
            Batch.shelf_id,
            Shelf.name.label("shelf_name"),
            Batch.stock_remaining,
            Batch.sell_price,
            Batch.cost_price,
            Batch.boxes_price,
            Batch.units_per_box,
            Batch.items_per_unit,
            Batch.status,
        )
        .outerjoin(Product, Batch.product_id == Product.id)
        .outerjoin(Shelf, Batch.shelf_id == Shelf.id)
        .filter(
            Batch.status == BatchStatus.active,
            Batch.stock_remaining > 0,
            or_(Product.status.is_(None), Product.status != "reported"),
            or_(
                Batch.batch_no.ilike(search),
                Batch.barcode.ilike(search),
                Batch.reference_batch_no.ilike(search),
                Batch.reference_product_name.ilike(search),
                Product.name.ilike(search),
                Product.barcode.ilike(search),
                Product.brand_name.ilike(search),
                Product.generic_name.ilike(search),
                Product.medicine_formula.ilike(search),
            ),
        )
        .order_by(Batch.reference_sort_order.is_(None), Batch.reference_sort_order.asc(), Batch.id.desc())
        .limit(limit)
        .all()
    )
    return [SaleSearchBatchResponse(**row._mapping) for row in rows]


def invoice_number(db: Session, prefix: str) -> str:
    lookup_prefix = prefix.lower()
    next_number = 1
    existing_numbers = (
        db.query(Sale.invoice_number)
        .filter(Sale.invoice_number.ilike(f"{lookup_prefix}-%"))
        .all()
    )
    for (value,) in existing_numbers:
        parts = str(value or "").rsplit("-", 1)
        if len(parts) == 2 and parts[0].lower() == lookup_prefix and parts[1].isdigit():
            next_number = max(next_number, int(parts[1]) + 1)
    return f"{prefix}-{next_number}"


def attach_customer_due(db: Session, sale_in: SaleCreate, customer_due: float) -> Optional[int]:
    customer_id = sale_in.customer_id
    if customer_id:
        customer = db.query(Customer).filter(Customer.id == customer_id).with_for_update().first()
        if customer:
            customer.due_amount = float(customer.due_amount or 0) + customer_due
        return customer_id
    if not customer_id and (sale_in.customer_name or sale_in.customer_phone) and sale_in.customer_name != "Walk-in":
        customer = None
        if sale_in.customer_phone:
            customer = db.query(Customer).filter(Customer.phone == sale_in.customer_phone).with_for_update().first()
        if not customer:
            customer = Customer(name=sale_in.customer_name or "Walk-in", phone=sale_in.customer_phone, due_amount=0)
            db.add(customer)
            db.flush()
        customer.due_amount = float(customer.due_amount or 0) + customer_due
        customer_id = customer.id
    return customer_id


def sale_batch_ids(sale_in: SaleCreate) -> set[int]:
    return {
        item.batch_id
        for item in sale_in.items
        if (item.item_type or "product").lower() != "custom" and item.batch_id is not None
    }


def lock_batches(db: Session, batch_ids: set[int]) -> dict[int, Batch]:
    if not batch_ids:
        return {}
    batches = {
        batch.id: batch
        for batch in (
            db.query(Batch)
            .filter(Batch.id.in_(batch_ids))
            .order_by(Batch.id.asc())
            .with_for_update()
            .populate_existing()
            .all()
        )
    }
    missing = sorted(batch_ids - batches.keys())
    if missing:
        raise HTTPException(status_code=400, detail=f"Batch {missing[0]} not found")
    return batches


def load_sale_batches(db: Session, sale_in: SaleCreate, *, lock: bool) -> dict[int, Batch]:
    batch_ids = sale_batch_ids(sale_in)
    if lock:
        return lock_batches(db, batch_ids)
    return {
        batch.id: batch
        for batch in db.query(Batch).filter(Batch.id.in_(batch_ids)).all()
    }


def add_sale_items(
    db: Session,
    sale: Sale,
    sale_in: SaleCreate,
    *,
    decrement_stock: bool,
    batches: dict[int, Batch] | None = None,
) -> None:
    batches = batches if batches is not None else load_sale_batches(db, sale_in, lock=decrement_stock)
    reference_stock_delta_by_product: dict[int, float] = {}
    for item_in in sale_in.items:
        item_type = (item_in.item_type or "product").lower()
        item_data = item_in.model_dump()
        item_data["sale_id"] = sale.id
        item_data["payable_amount"] = sale_item_payable(
            item_in.amount,
            item_in.discount_amount,
            item_in.discount_percent,
        )
        if item_type == "custom":
            description = (item_in.product_name or "").strip()
            if not description:
                raise HTTPException(status_code=400, detail="Custom sale item description is required")
            item_data["item_type"] = "custom"
            item_data["product_id"] = None
            item_data["batch_id"] = None
            item_data["product_name"] = description
            item_data["batch_no"] = "Custom"
            item_data["sale_type"] = "Custom"
            item_data["qt_in_box"] = 0
            item_data["qt_in_units"] = item_in.qt_in_units or 1
            item_data["total_qty"] = item_in.total_qty or 1
            item_data["cost_price"] = item_in.cost_price or 0
        else:
            if item_in.batch_id is None:
                raise HTTPException(status_code=400, detail="Batch is required for product sale items")
            batch = batches.get(item_in.batch_id)
            if not batch:
                raise HTTPException(status_code=400, detail=f"Batch {item_in.batch_id} not found")
            if batch.stock_remaining < item_in.total_qty:
                raise HTTPException(status_code=400, detail="Insufficient stock")
            if decrement_stock:
                batch.stock_remaining -= item_in.total_qty
                batch.stock_out += item_in.total_qty
                reference_stock_delta_by_product[batch.product_id] = (
                    reference_stock_delta_by_product.get(batch.product_id, 0)
                    - float(item_in.total_qty or 0)
                )
            item_data["item_type"] = "product"
            item_data["product_id"] = batch.product_id
            item_data["product_name"] = batch.product.name
            item_data["batch_no"] = batch.batch_no
        db.add(SaleItem(**item_data))
    for product_id in sorted(reference_stock_delta_by_product):
        adjust_reference_product_stock(
            db,
            product_id,
            remaining_delta=reference_stock_delta_by_product[product_id],
        )


def restore_sale_stock_and_items(
    db: Session,
    sale: Sale,
    *,
    batches: dict[int, Batch] | None = None,
) -> None:
    items = list(sale.items)
    batch_ids = {item.batch_id for item in items if item.batch_id is not None}
    batches = batches if batches is not None else lock_batches(db, batch_ids)
    reference_stock_delta_by_product: dict[int, float] = {}
    for item in items:
        batch = batches.get(item.batch_id) if item.batch_id is not None else None
        if batch:
            batch.stock_remaining = float(batch.stock_remaining or 0) + float(item.total_qty or 0)
            batch.stock_out = max(0, float(batch.stock_out or 0) - float(item.total_qty or 0))
            reference_stock_delta_by_product[batch.product_id] = (
                reference_stock_delta_by_product.get(batch.product_id, 0)
                + float(item.total_qty or 0)
            )
        db.delete(item)
    for product_id in sorted(reference_stock_delta_by_product):
        adjust_reference_product_stock(
            db,
            product_id,
            remaining_delta=reference_stock_delta_by_product[product_id],
        )
    db.flush()


def remove_customer_due(db: Session, sale: Sale) -> None:
    if not sale.customer_id or not sale.due:
        return
    customer = db.query(Customer).filter(Customer.id == sale.customer_id).with_for_update().first()
    if customer:
        customer.due_amount = max(0, float(customer.due_amount or 0) - float(sale.due or 0))


def sale_status_for_payload(sale_in: SaleCreate) -> SaleStatus:
    return SaleStatus.paid if sale_in.paid >= sale_in.total_payable else SaleStatus.partial


def require_sales_pin_if_enabled(db: Session, sale_in: SaleCreate, current_user: CurrentUser) -> None:
    profile = db.query(PharmacyProfile).order_by(PharmacyProfile.id.asc()).first()
    if not profile or not profile.pin_required:
        return
    if not sale_in.sales_pin:
        raise HTTPException(status_code=400, detail="Sales PIN is required")
    if not current_user.sales_pin_hash or not verify_password(sale_in.sales_pin, current_user.sales_pin_hash):
        raise HTTPException(status_code=403, detail="Invalid sales PIN")


def apply_sale_payload(sale: Sale, sale_in: SaleCreate, customer_due: float, customer_id: Optional[int], status: SaleStatus) -> None:
    sale.customer_id = customer_id
    sale.customer_name = sale_in.customer_name
    sale.customer_phone = sale_in.customer_phone
    sale.doctor_name = sale_in.doctor_name
    sale.date = sale_in.date
    sale.time = sale_in.time
    sale.total_amount = sale_in.total_amount
    sale.discount_percent = sale_in.discount_percent
    sale.discount_amount = sale_in.discount_amount
    sale.total_payable = sale_in.total_payable
    sale.paid = sale_in.paid
    sale.due = customer_due
    sale.change_returned = sale_in.change_returned
    sale.payment_method = PaymentMethod.cash
    sale.status = status


def apply_sale_filters(
    query,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    time_from: Optional[time] = None,
    time_to: Optional[time] = None,
    query_text: Optional[str] = None,
    invoice: Optional[str] = None,
    status: Optional[SaleStatus] = None,
):
    if date_from:
        query = query.filter(Sale.date >= date_from)
    if date_to:
        query = query.filter(Sale.date <= date_to)
    if time_from:
        query = query.filter(Sale.time >= time_from)
    if time_to:
        query = query.filter(Sale.time <= time_to)
    if status:
        query = query.filter(Sale.status == status)
    if invoice:
        query = query.filter(Sale.invoice_number.ilike(f"%{invoice.strip()}%"))
    if query_text:
        search = f"%{query_text.strip()}%"
        query = query.filter(
            or_(
                Sale.invoice_number.ilike(search),
                Sale.customer_name.ilike(search),
                Sale.customer_phone.ilike(search),
                Sale.items.any(SaleItem.product_name.ilike(search)),
                Sale.items.any(SaleItem.batch_no.ilike(search)),
            )
        )
    return query


@router.post("/api/sales", response_model=SaleResponse, status_code=201)
def create_sale(
    sale_in: SaleCreate,
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
):
    require_sales_pin_if_enabled(db, sale_in, current_user)
    new_invoice_number = invoice_number(db, "Invoice")
    batches = load_sale_batches(db, sale_in, lock=True)
    customer_due = max(0, sale_in.total_payable - sale_in.paid)
    customer_id = attach_customer_due(db, sale_in, customer_due)
    sale = Sale(
        invoice_number=new_invoice_number,
        user_id=current_user.id,
    )
    apply_sale_payload(
        sale,
        sale_in,
        customer_due,
        customer_id,
        sale_status_for_payload(sale_in),
    )
    db.add(sale)
    db.flush()
    add_sale_items(db, sale, sale_in, decrement_stock=True, batches=batches)
    db.commit()
    db.refresh(sale)
    return sale


@router.put("/api/sales/{sale_id}", response_model=SaleResponse)
def update_sale(
    sale_id: int,
    sale_in: SaleCreate,
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
):
    sale = (
        db.query(Sale)
        .options(selectinload(Sale.items), selectinload(Sale.returns))
        .filter(Sale.id == sale_id)
        .with_for_update()
        .first()
    )
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found")
    if sale.status == SaleStatus.draft:
        raise HTTPException(status_code=400, detail="Use draft checkout to edit draft sales")
    if sale.status == SaleStatus.returned or sale.returns:
        raise HTTPException(status_code=409, detail="Sales with returns cannot be edited")

    require_sales_pin_if_enabled(db, sale_in, current_user)
    batch_ids = {item.batch_id for item in sale.items if item.batch_id is not None} | sale_batch_ids(sale_in)
    batches = lock_batches(db, batch_ids)
    remove_customer_due(db, sale)
    restore_sale_stock_and_items(db, sale, batches=batches)

    customer_due = max(0, sale_in.total_payable - sale_in.paid)
    customer_id = attach_customer_due(db, sale_in, customer_due)
    apply_sale_payload(
        sale,
        sale_in,
        customer_due,
        customer_id,
        sale_status_for_payload(sale_in),
    )
    add_sale_items(db, sale, sale_in, decrement_stock=True, batches=batches)
    db.commit()
    db.refresh(sale)
    return sale


@router.delete("/api/sales/{sale_id}")
def delete_sale(
    sale_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
):
    sale = (
        db.query(Sale)
        .options(selectinload(Sale.items), selectinload(Sale.returns))
        .filter(Sale.id == sale_id)
        .with_for_update()
        .first()
    )
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found")
    if sale.status == SaleStatus.draft:
        raise HTTPException(status_code=400, detail="Use the draft sales action to delete draft sales")
    if sale.status == SaleStatus.returned or sale.returns:
        raise HTTPException(status_code=409, detail="Sales with returns cannot be deleted")

    batches = lock_batches(db, {item.batch_id for item in sale.items if item.batch_id is not None})
    remove_customer_due(db, sale)
    restore_sale_stock_and_items(db, sale, batches=batches)
    invoice = sale.invoice_number
    db.delete(sale)
    db.commit()
    return {"message": f"Sale {invoice} deleted"}


@router.post("/api/draft-sales", response_model=SaleResponse, status_code=201)
def create_draft_sale(
    sale_in: SaleCreate,
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
):
    new_invoice_number = invoice_number(db, "draft")
    sale = Sale(
        invoice_number=new_invoice_number,
        user_id=current_user.id,
    )
    apply_sale_payload(sale, sale_in, max(0, sale_in.total_payable - sale_in.paid), sale_in.customer_id, SaleStatus.draft)
    db.add(sale)
    db.flush()
    add_sale_items(db, sale, sale_in, decrement_stock=False)
    db.commit()
    db.refresh(sale)
    return sale


@router.put("/api/draft-sales/{sale_id}", response_model=SaleResponse)
def update_draft_sale(
    sale_id: int,
    sale_in: SaleCreate,
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
):
    sale = db.get(Sale, sale_id)
    if not sale:
        raise HTTPException(status_code=404, detail="Draft sale not found")
    if sale.status != SaleStatus.draft:
        raise HTTPException(status_code=400, detail="Only draft sales can be updated")

    for item in list(sale.items):
        db.delete(item)
    db.flush()

    apply_sale_payload(sale, sale_in, max(0, sale_in.total_payable - sale_in.paid), sale_in.customer_id, SaleStatus.draft)
    add_sale_items(db, sale, sale_in, decrement_stock=False)
    db.commit()
    db.refresh(sale)
    return sale


@router.post("/api/draft-sales/{sale_id}/checkout", response_model=SaleResponse)
def checkout_draft_sale(
    sale_id: int,
    sale_in: SaleCreate,
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
):
    sale = db.get(Sale, sale_id)
    if not sale:
        raise HTTPException(status_code=404, detail="Draft sale not found")
    if sale.status != SaleStatus.draft:
        raise HTTPException(status_code=400, detail="Only draft sales can be checked out")

    require_sales_pin_if_enabled(db, sale_in, current_user)
    batches = load_sale_batches(db, sale_in, lock=True)
    for item in list(sale.items):
        db.delete(item)
    db.flush()

    customer_due = max(0, sale_in.total_payable - sale_in.paid)
    customer_id = attach_customer_due(db, sale_in, customer_due)
    sale.invoice_number = invoice_number(db, "Invoice")
    apply_sale_payload(
        sale,
        sale_in,
        customer_due,
        customer_id,
        sale_status_for_payload(sale_in),
    )
    add_sale_items(db, sale, sale_in, decrement_stock=True, batches=batches)
    db.commit()
    db.refresh(sale)
    return sale


@router.delete("/api/draft-sales/{sale_id}")
def delete_draft_sale(sale_id: int, db: Annotated[Session, Depends(get_db)], current_user: CurrentUser):
    sale = db.get(Sale, sale_id)
    if not sale:
        raise HTTPException(status_code=404, detail="Draft sale not found")
    if sale.status != SaleStatus.draft:
        raise HTTPException(status_code=400, detail="Only draft sales can be deleted")
    db.delete(sale)
    db.commit()
    return {"message": "Draft sale deleted"}


@router.get("/api/sales", response_model=list[SaleResponse] | PagedSalesResponse)
def list_sales(
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    time_from: Optional[time] = Query(default=None),
    time_to: Optional[time] = Query(default=None),
    query_text: Optional[str] = Query(default=None, alias="q"),
    invoice: Optional[str] = Query(default=None),
    status: Optional[SaleStatus] = Query(default=None),
    skip: int = 0,
    limit: int = 50,
    paged: bool = False,
):
    query = apply_sale_filters(
        db.query(Sale).options(selectinload(Sale.items), selectinload(Sale.returns)),
        date_from,
        date_to,
        time_from,
        time_to,
        query_text,
        invoice,
        status,
    )
    if status is None:
        query = query.filter(Sale.status != SaleStatus.draft)
    total = query.count() if paged else 0
    items = query.order_by(invoice_order_expression().desc(), Sale.date.desc(), Sale.id.desc()).offset(skip).limit(limit).all()
    if paged:
        return PagedSalesResponse(items=items, total=total, skip=skip, limit=limit)
    return items


@router.get("/api/reports/sales-summary", response_model=SalesSummaryResponse)
def sales_summary(
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    time_from: Optional[time] = Query(default=None),
    time_to: Optional[time] = Query(default=None),
    query_text: Optional[str] = Query(default=None, alias="q"),
    invoice: Optional[str] = Query(default=None),
    status: Optional[SaleStatus] = Query(default=None),
):
    query = apply_sale_filters(
        db.query(Sale).options(selectinload(Sale.items), selectinload(Sale.returns)),
        date_from,
        date_to,
        time_from,
        time_to,
        query_text,
        invoice,
        status,
    )
    if status is None:
        query = query.filter(Sale.status != SaleStatus.draft)
    rows = query.all()
    gross_sales = sum(original_sale_amount(row) for row in rows)
    total_discount = sum(original_sale_discount(row) for row in rows)
    sales_returns = sum(sale_return_amount(row) for row in rows)
    net_sales = sum(original_sale_payable(row) - sale_return_amount(row) for row in rows)
    retained_overpayment = sum(
        retained_sale_overpayment(
            original_sale_paid(row),
            original_sale_payable(row),
            original_sale_change_returned(row),
        )
        for row in rows
    )
    total_cost = sum(remaining_sale_cost(row) for row in rows)
    pending = sum(float(row.due or 0) for row in rows)
    return SalesSummaryResponse(
        gross_sales=round(gross_sales, 2),
        total_discount=round(total_discount, 2),
        sales_returns=round(sales_returns, 2),
        net_sales=round(net_sales, 2),
        total_cost=round(total_cost, 2),
        net_revenue=round(net_sales + retained_overpayment - total_cost, 2),
        pending=round(pending, 2),
    )


@router.get("/api/sales/by-invoice/{invoice_number}", response_model=ReturnableSaleResponse)
def get_sale_by_invoice(invoice_number: str, db: Annotated[Session, Depends(get_db)], current_user: CurrentUser):
    normalized_invoice = invoice_number.strip()
    query = db.query(Sale).options(
        selectinload(Sale.items).selectinload(SaleItem.product),
        selectinload(Sale.returns),
    ).filter(Sale.status.notin_([SaleStatus.draft, SaleStatus.void]))
    sale = query.filter(func.lower(Sale.invoice_number) == normalized_invoice.lower()).first()
    if not sale and normalized_invoice.isdigit():
        sale = query.filter(Sale.id == int(normalized_invoice)).first()
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found")
    return sale


@router.get("/api/sales/return-search", response_model=PagedReturnSaleSearchResponse)
def return_sale_search(
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
    q: str = Query(min_length=2),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
):
    search_text = q.strip()
    if len(search_text) < 2:
        raise HTTPException(status_code=400, detail="Enter at least 2 characters of the product name")
    search = literal_contains_pattern(search_text)
    base_query = db.query(Sale).filter(
        Sale.status.notin_([SaleStatus.draft, SaleStatus.void]),
        Sale.items.any(and_(
            SaleItem.product_name.ilike(search, escape="\\"),
            SaleItem.batch_id.isnot(None),
            SaleItem.item_type != "custom",
        )),
    )
    total = base_query.count()
    sales = (
        base_query.options(selectinload(Sale.items), selectinload(Sale.returns))
        .order_by(Sale.date.desc(), Sale.time.desc(), Sale.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    items = []
    normalized_search = search_text.casefold()
    for sale in sales:
        matching_items = [
            item for item in sale.items
            if normalized_search in (item.product_name or "").casefold() and item.batch_id is not None
        ]
        batch_ids = {item.batch_id for item in matching_items}
        quantity_sold = sum(float(item.total_qty or 0) for item in matching_items)
        reference_returned = sum(float(item.reference_qty_returned or 0) for item in matching_items)
        actual_returned = sum(
            float(return_row.qty_returned or 0)
            for return_row in sale.returns
            if return_row.batch_id in batch_ids
        )
        quantity_returned = min(quantity_sold, reference_returned + actual_returned)
        product_names = ", ".join(dict.fromkeys(item.product_name for item in matching_items if item.product_name))
        items.append(ReturnSaleSearchRow(
            sale_id=sale.id,
            invoice_number=sale.invoice_number,
            purchase_date=sale.date,
            purchase_time=sale.time,
            customer_name=sale.customer_name,
            status=sale.status,
            product_names=product_names or search_text,
            quantity_sold=quantity_sold,
            quantity_returned=quantity_returned,
            returnable_quantity=max(0, quantity_sold - quantity_returned),
        ))
    return PagedReturnSaleSearchResponse(items=items, total=total, skip=skip, limit=limit)


def apply_product_sales_filters(query, date_from: Optional[date] = None, date_to: Optional[date] = None, query_text: Optional[str] = None):
    query = query.filter(Sale.status != SaleStatus.draft)
    if date_from:
        query = query.filter(Sale.date >= date_from)
    if date_to:
        query = query.filter(Sale.date <= date_to)
    if query_text:
        search = f"%{query_text.strip()}%"
        query = query.filter(
            or_(
                Product.name.ilike(search),
                Product.dose.ilike(search),
                Product.generic_name.ilike(search),
                SaleItem.product_name.ilike(search),
            )
        )
    return query


def has_reference_product_sales(db: Session) -> bool:
    return db.query(ReferenceProductSale).count() >= 145


def apply_reference_product_sales_filters(query, query_text: Optional[str] = None):
    if query_text:
        search = f"%{query_text.strip()}%"
        query = query.filter(
            or_(
                ReferenceProductSale.product_name.ilike(search),
                ReferenceProductSale.dose.ilike(search),
                ReferenceProductSale.generic_name.ilike(search),
            )
        )
    return query


def reference_product_sale_ids_query(db: Session, reference_product: ReferenceProductSale, date_from: Optional[date], date_to: Optional[date]):
    product_name = (reference_product.product_name or "").strip()
    if not product_name:
        return None
    normalized_name = product_name.lower()
    normalized_dose = (reference_product.dose or "").strip().lower()
    precise_matches = [func.lower(Product.name) == normalized_name]
    if normalized_dose:
        precise_matches.extend([
            func.lower(Product.name) == f"{normalized_name} {normalized_dose}",
            and_(func.lower(Product.name) == normalized_name, func.lower(Product.dose) == normalized_dose),
        ])

    def build_query(match_condition):
        query = (
            db.query(Sale.id.label("sale_id"))
            .join(SaleItem, SaleItem.sale_id == Sale.id)
            .join(Product, Product.id == SaleItem.product_id)
            .filter(Sale.status != SaleStatus.draft)
            .filter(match_condition)
        )
        if date_from:
            query = query.filter(Sale.date >= date_from)
        if date_to:
            query = query.filter(Sale.date <= date_to)
        return query.group_by(Sale.id).subquery()

    precise_query = build_query(or_(*precise_matches))
    if (db.query(func.count()).select_from(precise_query).scalar() or 0) > 0:
        return precise_query
    return build_query(func.lower(SaleItem.product_name) == normalized_name)


@router.get("/api/reports/product-sales", response_model=list[ProductSalesHistoryRow] | PagedProductSalesHistoryResponse)
def product_sales_history(
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    query_text: Optional[str] = Query(default=None, alias="q"),
    skip: int = 0,
    limit: int = 100,
    paged: bool = False,
):
    if not date_from and not date_to and has_reference_product_sales(db):
        query = apply_reference_product_sales_filters(db.query(ReferenceProductSale), query_text)
        total = query.count() if paged else 0
        rows = query.order_by(ReferenceProductSale.sort_order.asc(), ReferenceProductSale.id.asc()).offset(skip).limit(limit).all()
        items = [
            ProductSalesHistoryRow(
                product_id=-row.id,
                product_name=row.product_name,
                dose=row.dose,
                generic_name=row.generic_name,
                sold_quantity=float(row.sold_quantity or 0),
            )
            for row in rows
        ]
        if paged:
            return PagedProductSalesHistoryResponse(items=items, total=total, skip=skip, limit=limit)
        return items
    query = (
        db.query(
            Product.id.label("product_id"),
            Product.name.label("product_name"),
            Product.dose.label("dose"),
            Product.generic_name.label("generic_name"),
            func.coalesce(func.sum(SaleItem.total_qty), 0).label("sold_quantity"),
        )
        .join(SaleItem, SaleItem.product_id == Product.id)
        .join(Sale, SaleItem.sale_id == Sale.id)
    )
    query = apply_product_sales_filters(query, date_from, date_to, query_text)
    query = query.group_by(Product.id, Product.name, Product.dose, Product.generic_name)
    total = query.count() if paged else 0
    rows = query.order_by(Product.name.asc(), Product.id.asc()).offset(skip).limit(limit).all()
    items = [
        ProductSalesHistoryRow(
            product_id=row.product_id,
            product_name=row.product_name,
            dose=row.dose,
            generic_name=row.generic_name,
            sold_quantity=float(row.sold_quantity or 0),
        )
        for row in rows
    ]
    if paged:
        return PagedProductSalesHistoryResponse(items=items, total=total, skip=skip, limit=limit)
    return items


@router.get("/api/reports/product-sales/{product_id}", response_model=PagedProductSaleInvoiceHistoryResponse)
def product_sale_invoice_history(
    product_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    skip: int = 0,
    limit: int = 50,
):
    if product_id < 0:
        reference_product = db.get(ReferenceProductSale, abs(product_id))
        if not reference_product:
            return PagedProductSaleInvoiceHistoryResponse(items=[], total=0, skip=skip, limit=limit)
        explicit_query = db.query(ReferenceProductSaleInvoice).filter(ReferenceProductSaleInvoice.product_name == reference_product.product_name)
        if reference_product.dose:
            explicit_query = explicit_query.filter(ReferenceProductSaleInvoice.dose == reference_product.dose)
        else:
            explicit_query = explicit_query.filter(ReferenceProductSaleInvoice.dose.is_(None))
        if explicit_query.count() == 0:
            sale_ids = reference_product_sale_ids_query(db, reference_product, date_from, date_to)
            if sale_ids is None:
                return PagedProductSaleInvoiceHistoryResponse(items=[], total=0, skip=skip, limit=limit)
            total = db.query(func.count()).select_from(sale_ids).scalar() or 0
            sales = (
                db.query(Sale)
                .join(sale_ids, Sale.id == sale_ids.c.sale_id)
                .order_by(invoice_order_expression().asc(), Sale.date.asc(), Sale.id.asc())
                .offset(skip)
                .limit(limit)
                .all()
            )
            return PagedProductSaleInvoiceHistoryResponse(
                items=[
                    ProductSaleInvoiceHistoryRow(
                        sale_id=sale.id,
                        invoice_number=sale.invoice_number,
                        date=sale.date,
                        time=sale.time,
                        total_amount=float(sale.total_amount or 0),
                        discount_percent=float(sale.discount_percent) if sale.discount_percent is not None else None,
                        discount_amount=float(sale.discount_amount) if sale.discount_amount is not None else None,
                        total_payable=float(sale.total_payable or 0),
                        paid=float(sale.paid or 0),
                        due=float(sale.due or 0),
                        change_returned=float(sale.change_returned or 0),
                    )
                    for sale in sales
                ],
                total=total,
                skip=skip,
                limit=limit,
            )
        query = explicit_query
        if date_from:
            query = query.filter(ReferenceProductSaleInvoice.date >= date_from)
        if date_to:
            query = query.filter(ReferenceProductSaleInvoice.date <= date_to)
        total = query.count()
        rows = query.order_by(ReferenceProductSaleInvoice.sort_order.asc(), ReferenceProductSaleInvoice.id.asc()).offset(skip).limit(limit).all()
        invoice_numbers = [row.invoice_number for row in rows]
        sales = {
            sale.invoice_number: sale
            for sale in db.query(Sale).filter(Sale.invoice_number.in_(invoice_numbers)).all()
        } if invoice_numbers else {}
        return PagedProductSaleInvoiceHistoryResponse(
            items=[
                ProductSaleInvoiceHistoryRow(
                    sale_id=sales[row.invoice_number].id if row.invoice_number in sales else -row.id,
                    invoice_number=row.invoice_number,
                    date=row.date,
                    time=sales[row.invoice_number].time if row.invoice_number in sales else time(hour=0, minute=0),
                    total_amount=float(row.total_amount or 0),
                    discount_percent=float(row.discount_percent or 0),
                    discount_amount=float(row.discount_amount or 0),
                    total_payable=float(row.total_payable or 0),
                    paid=float(row.paid or 0),
                    due=float(row.due or 0),
                    change_returned=float(row.change_returned or 0),
                )
                for row in rows
            ],
            total=total,
            skip=skip,
            limit=limit,
        )
    sale_ids_query = (
        db.query(Sale.id.label("sale_id"))
        .join(SaleItem, SaleItem.sale_id == Sale.id)
        .filter(SaleItem.product_id == product_id, Sale.status != SaleStatus.draft)
    )
    if date_from:
        sale_ids_query = sale_ids_query.filter(Sale.date >= date_from)
    if date_to:
        sale_ids_query = sale_ids_query.filter(Sale.date <= date_to)
    sale_ids = sale_ids_query.group_by(Sale.id).subquery()
    total = db.query(func.count()).select_from(sale_ids).scalar() or 0
    rows = (
        db.query(Sale)
        .join(sale_ids, Sale.id == sale_ids.c.sale_id)
        .order_by(invoice_order_expression().desc(), Sale.date.desc(), Sale.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    return PagedProductSaleInvoiceHistoryResponse(
        items=[
            ProductSaleInvoiceHistoryRow(
                sale_id=sale.id,
                invoice_number=sale.invoice_number,
                date=sale.date,
                time=sale.time,
                total_amount=float(sale.total_amount or 0),
                discount_percent=float(sale.discount_percent) if sale.discount_percent is not None else None,
                discount_amount=float(sale.discount_amount) if sale.discount_amount is not None else None,
                total_payable=float(sale.total_payable or 0),
                paid=float(sale.paid or 0),
                due=float(sale.due or 0),
                change_returned=float(sale.change_returned or 0),
            )
            for sale in rows
        ],
        total=total,
        skip=skip,
        limit=limit,
    )


@router.get("/api/sales/{sale_id}", response_model=SaleResponse)
def get_sale(sale_id: int, db: Annotated[Session, Depends(get_db)], current_user: CurrentUser):
    sale = db.get(Sale, sale_id)
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found")
    return sale


@router.post("/api/sales/{sale_id}/generate-invoice")
def generate_invoice(sale_id: int, db: Annotated[Session, Depends(get_db)], current_user: CurrentUser):
    sale = db.get(Sale, sale_id)
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found")
    return {
        "invoice_number": sale.invoice_number,
        "date": sale.date,
        "time": sale.time,
        "items": [
            {
                "product_name": i.product_name,
                "batch_no": i.batch_no,
                "qty": i.total_qty,
                "rate": i.rate,
                "amount": i.amount,
            }
            for i in sale.items
        ],
        "total_payable": sale.total_payable,
        "paid": sale.paid,
        "due": sale.due,
    }


@router.get("/api/recent-sales", response_model=list[SaleResponse])
def recent_sales(
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
    query_text: Optional[str] = Query(default=None, alias="q"),
    skip: int = 0,
    limit: int = 20,
):
    query = apply_sale_filters(db.query(Sale), query_text=query_text).filter(Sale.status != SaleStatus.draft)
    return query.order_by(Sale.date.desc(), Sale.id.desc()).offset(skip).limit(limit).all()


@router.get("/api/draft-sales", response_model=list[SaleResponse] | PagedSalesResponse)
def draft_sales(
    db: Annotated[Session, Depends(get_db)],
    current_user: CurrentUser,
    query_text: Optional[str] = Query(default=None, alias="q"),
    skip: int = 0,
    limit: int = 20,
    paged: bool = False,
):
    query = apply_sale_filters(db.query(Sale), query_text=query_text, status=SaleStatus.draft)
    total = query.count() if paged else 0
    items = query.order_by(Sale.date.desc(), Sale.id.desc()).offset(skip).limit(limit).all()
    if paged:
        return PagedSalesResponse(items=items, total=total, skip=skip, limit=limit)
    return items


@router.post("/api/sales/{sale_id}/save-draft", response_model=SaleResponse)
def save_draft(sale_id: int, update_in: SaleUpdate, db: Annotated[Session, Depends(get_db)], current_user: CurrentUser):
    sale = db.get(Sale, sale_id)
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found")
    sale.status = SaleStatus.draft
    db.commit()
    db.refresh(sale)
    return sale

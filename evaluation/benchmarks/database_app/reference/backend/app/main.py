import os

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import ForeignKey, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

engine = create_engine(os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+psycopg://", 1))
app = FastAPI()


class Base(DeclarativeBase):
    pass


@app.get("/health")
def health():
    return {"status": "ok"}


class Warehouse(Base):
    __tablename__ = "warehouses"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]


class Stock(Base):
    __tablename__ = "stock"
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)
    quantity: Mapped[int]


Base.metadata.create_all(engine)


class Named(BaseModel):
    name: str = Field(min_length=1)


class StockIn(BaseModel):
    warehouse_id: int
    product_id: int
    quantity: int = Field(ge=1)


class Transfer(BaseModel):
    product_id: int
    from_warehouse_id: int
    to_warehouse_id: int
    quantity: int = Field(ge=1)


def make(model, data):
    with Session(engine) as session:
        row = model(name=data.name)
        session.add(row)
        session.commit()
        return {"id": row.id, "name": row.name}


@app.post("/warehouses", status_code=201)
def warehouse(data: Named):
    return make(Warehouse, data)


@app.post("/products", status_code=201)
def product(data: Named):
    return make(Product, data)


def need(session, model, row_id, **options):
    return session.get(model, row_id, **options) or missing()


def missing():
    raise HTTPException(404)


def add(session, warehouse_id, product_id, quantity):
    row = session.get(Stock, (warehouse_id, product_id))
    if row:
        row.quantity += quantity
    else:
        session.add(Stock(warehouse_id=warehouse_id, product_id=product_id, quantity=quantity))


@app.post("/stock", status_code=201)
def add_stock(data: StockIn):
    with Session(engine) as session:
        need(session, Product, data.product_id, with_for_update=True)
        need(session, Warehouse, data.warehouse_id)
        add(session, data.warehouse_id, data.product_id, data.quantity)
        session.commit()
    return data


@app.post("/transfers", status_code=201)
def transfer(data: Transfer):
    if data.from_warehouse_id == data.to_warehouse_id:
        raise HTTPException(422)
    with Session(engine) as session:
        need(session, Product, data.product_id, with_for_update=True)
        need(session, Warehouse, data.from_warehouse_id)
        need(session, Warehouse, data.to_warehouse_id)
        source = session.get(Stock, (data.from_warehouse_id, data.product_id))
        if not source or source.quantity < data.quantity:
            raise HTTPException(409)
        source.quantity -= data.quantity
        add(session, data.to_warehouse_id, data.product_id, data.quantity)
        session.commit()
    return data


@app.get("/warehouses/{warehouse_id}/stock")
def stock(warehouse_id: int):
    with Session(engine) as session:
        need(session, Warehouse, warehouse_id)
        rows = session.scalars(select(Stock).where(Stock.warehouse_id == warehouse_id, Stock.quantity > 0))
        return [{"product_id": r.product_id, "quantity": r.quantity} for r in rows]

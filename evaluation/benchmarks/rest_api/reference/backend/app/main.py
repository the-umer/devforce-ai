from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query

app = FastAPI()
Unit = Literal["celsius", "fahrenheit", "kelvin"]
TO_KELVIN = {"celsius": lambda v: v + 273.15, "fahrenheit": lambda v: (v + 459.67) * 5 / 9, "kelvin": lambda v: v}
FROM_KELVIN = {"celsius": lambda k: k - 273.15, "fahrenheit": lambda k: k * 9 / 5 - 459.67, "kelvin": lambda k: k}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/convert")
def convert(value: float, source: Annotated[Unit, Query(alias="from")], to: Unit):
    kelvin = TO_KELVIN[source](value)
    if kelvin < -1e-9:
        raise HTTPException(422, "below absolute zero")
    return {"value": round(FROM_KELVIN[to](kelvin), 6), "unit": to}

"""Product catalog registry."""

from __future__ import annotations

from billing.models import Product


class Catalog:
    def __init__(self, products: list[Product] | None = None) -> None:
        self._products: dict[str, Product] = {}
        for p in products or []:
            self.add(p)

    def add(self, product: Product) -> None:
        self._products[product.sku] = product

    def get(self, sku: str) -> Product:
        if sku not in self._products:
            raise KeyError(f"Unknown SKU: {sku}")
        return self._products[sku]

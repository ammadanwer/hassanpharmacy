import test from "node:test";
import assert from "node:assert/strict";

import { saleMarginDetails, totalSaleMarginDetails } from "./saleMargin.js";

test("uses sale-price margin as the maximum break-even discount", () => {
  const result = saleMarginDetails({ pricingQty: 1, totalQty: 1, rate: 100, costPrice: 80 });
  assert.equal(result.known, true);
  assert.equal(result.pricingUnitCost, 80);
  assert.equal(result.marginPercent, 20);
  assert.equal(result.maxDiscountPercent, 20);
});

test("compares box sale price with the cost of every tablet in the box", () => {
  const result = saleMarginDetails({ pricingQty: 1, totalQty: 12, rate: 150, costPrice: 10 });
  assert.equal(result.pricingUnitCost, 120);
  assert.equal(result.marginPercent, 20);
  assert.equal(result.maxDiscountPercent, 20);
});

test("uses an edited sale price and reports below-cost pricing", () => {
  const result = saleMarginDetails({ pricingQty: 2, totalQty: 2, rate: 8, costPrice: 10 });
  assert.equal(result.marginPercent, -25);
  assert.equal(result.maxDiscountPercent, 0);
});

test("returns no guidance when cost or sale pricing is unavailable", () => {
  assert.equal(saleMarginDetails({ pricingQty: 1, totalQty: 1, rate: 100, costPrice: null }).known, false);
  assert.equal(saleMarginDetails({ pricingQty: 1, totalQty: 1, rate: 0, costPrice: 80 }).known, false);
  assert.equal(saleMarginDetails({ itemType: "custom", pricingQty: 1, totalQty: 1, rate: 100, costPrice: 0 }).known, false);
});

test("calculates the overall margin from the final payable and total cost", () => {
  const result = totalSaleMarginDetails({ saleAmount: 250, costAmount: 200 });
  assert.equal(result.known, true);
  assert.equal(result.profitAmount, 50);
  assert.equal(result.marginPercent, 20);
  assert.equal(result.maxDiscountPercent, 20);
});

test("shows a negative overall margin but allows no further safe discount", () => {
  const result = totalSaleMarginDetails({ saleAmount: 80, costAmount: 100 });
  assert.equal(result.profitAmount, -20);
  assert.equal(result.marginPercent, -25);
  assert.equal(result.maxDiscountPercent, 0);
});

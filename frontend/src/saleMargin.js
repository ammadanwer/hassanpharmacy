function optionalNumber(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

export function saleMarginDetails({ itemType = "product", pricingQty, totalQty, rate, costPrice } = {}) {
  if (String(itemType || "product").toLowerCase() === "custom") {
    return { known: false, pricingUnitCost: null, marginPercent: null, maxDiscountPercent: null };
  }

  const pricingQuantity = optionalNumber(pricingQty);
  const stockQuantity = optionalNumber(totalQty);
  const salePrice = optionalNumber(rate);
  const stockUnitCost = optionalNumber(costPrice);
  if (
    pricingQuantity === null || pricingQuantity <= 0
    || stockQuantity === null || stockQuantity < 0
    || salePrice === null || salePrice <= 0
    || stockUnitCost === null || stockUnitCost < 0
  ) {
    return { known: false, pricingUnitCost: null, marginPercent: null, maxDiscountPercent: null };
  }

  const grossAmount = pricingQuantity * salePrice;
  const totalCost = stockQuantity * stockUnitCost;
  const pricingUnitCost = totalCost / pricingQuantity;
  const totalMargin = totalSaleMarginDetails({ saleAmount: grossAmount, costAmount: totalCost });
  return {
    ...totalMargin,
    pricingUnitCost,
  };
}

export function totalSaleMarginDetails({ saleAmount, costAmount } = {}) {
  const sale = optionalNumber(saleAmount);
  const cost = optionalNumber(costAmount);
  if (sale === null || sale <= 0 || cost === null || cost < 0) {
    return { known: false, marginPercent: null, maxDiscountPercent: null, profitAmount: null };
  }
  const profitAmount = sale - cost;
  const marginPercent = (profitAmount / sale) * 100;
  return {
    known: true,
    marginPercent,
    maxDiscountPercent: Math.max(0, Math.min(100, marginPercent)),
    profitAmount,
  };
}

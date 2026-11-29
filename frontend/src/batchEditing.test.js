import assert from "node:assert/strict";
import test from "node:test";
import { batchEditPayload } from "./batchEditing.js";

const row = { stock_in: 10, stock_out: 10, stock_remaining: 0, updated_at: "2026-11-30T10:00:00.123456" };

test("a price edit from a depleted batch cannot send a zero-stock snapshot", () => {
  const payload = batchEditPayload(row, { stock_in: "10", stock_out: 10, stock_remaining: 0, sell_price: 12 });
  assert.deepEqual(payload, { sell_price: 12, expected_updated_at: row.updated_at });
});

test("intentional stock changes send total stock and the exact version, not computed counters", () => {
  const payload = batchEditPayload(row, { stock_in: 20, stock_out: 10, stock_remaining: 10 });
  assert.deepEqual(payload, { stock_in: 20, expected_updated_at: row.updated_at });
});

test("an intentional correction to zero is preserved for server validation", () => {
  const payload = batchEditPayload({ ...row, stock_out: 0 }, { stock_in: 0, stock_out: 0, stock_remaining: 0 });
  assert.equal(payload.stock_in, 0);
  assert.equal("stock_remaining" in payload, false);
});

// Stock out and remaining are owned by the server. Only an intentional change
// to Total Stock belongs in an edit request, guarded by the loaded row version.
export function batchEditPayload(row, payload) {
  const { stock_out, stock_remaining, ...changes } = payload;
  if (Number(changes.stock_in) === Number(row.stock_in)) delete changes.stock_in;
  return { ...changes, expected_updated_at: row.updated_at };
}

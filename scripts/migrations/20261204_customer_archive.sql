-- Apply before deploying the customer archive feature to Vercel/Neon.
-- Existing customers remain active; no sales or balances are changed.
ALTER TABLE customers ADD COLUMN IF NOT EXISTS is_archived BOOLEAN NOT NULL DEFAULT FALSE;

# ADR 0003 — Hosting and data region (partly decided, not provisioned)

- Status: **Database accepted by the owner (2026-12-11): Supabase, Singapore.** Every other item
  below is still proposed. Nothing has been provisioned or paid for.
- Date: 2026-12-06; updated 2026-12-11
- Phase: P00 (record only). Provisioning happens at P12, after the owner approves a budget.

## Owner decisions

- **2026-12-11: production database is Supabase (managed PostgreSQL + pgvector), Singapore
  region.** The owner chose it over AWS RDS, Neon, Google Cloud SQL, self-hosting on a VPS and
  Vietnamese clouds. The comparison was given in chat; RDS was recommended for private
  networking, and the owner preferred Supabase.
  - **Supabase is used as a Postgres database only.** Supabase Auth is not used: sign-in is
    Descope (ADR 0006/0007). The Supabase Data API and other client-facing products are not used.
  - **Prices were not checked.** Plan and cost are confirmed at P12 with the budget.
- Still open: the compute host for API and workers. The proposal is a VPS (AWS Lightsail
  Singapore) running the Compose stack, with the web on Vercel. Redis and the other items below
  are also open.

## Proposal (from handouts.md §1–2)

- Region: Singapore for compute and data (closest major region to Vietnamese users).
- Compute: AWS Lightsail Singapore CPU host(s), Docker Compose, Nginx behind Cloudflare WAF/CDN
  with origin lockdown. Two independent hosts plus an external load balancer for any HA claim. No
  Kubernetes initially; move to ECS/ALB and managed queues only if load warrants it.
- Database: managed PostgreSQL with pgvector (Supabase, Singapore, if available).
- Object storage: private Cloudflare R2 bucket; delivery only through short-lived signed URLs.
- Redis: two separate private instances (cache and broker) with TLS and ACLs.
- GPU: none always-on. Optional NVIDIA NIM or partner inference only, behind the provider gateway.

## Supabase checklist before P12

These were **not verified against current Supabase documentation**. Check each one when
provisioning, and record what you find here.

- **Network:**
  - Turn on SSL enforcement and network (IP) restrictions, so that only the API host can connect.
  - Use the database password only on the server. It never goes to the web or to the browser.
- **Data API:**
  - Disable the Data API (PostgREST), or at least keep our schema out of the exposed schemas.
  - Check Supabase's default grants to `anon`, `authenticated` and `service_role` on new tables
    in `public`. `service_role` bypasses RLS.
  - If those grants apply, migrations must revoke them, or our tables must move to their own
    schema. Add an integration test that lists every role able to read our tables.
- **Roles (ADR 0007):**
  - The migration role (Supabase's `postgres` role) owns the tables and creates `phimai_app`.
  - Create the runtime login role once, by hand, with NOBYPASSRLS and membership in
    `phimai_app` only. `provision_runtime_role` refuses non-local environments by design.
  - Then run the P01 privilege test against the hosted database.
- **Connection pooling:**
  - The transaction-local RLS setting is safe with a transaction-mode pooler.
  - Check whether psycopg's automatic prepared statements work through Supabase's pooler. If
    they do not, disable them (`prepare_threshold=None`) or connect in session mode.
- **Extensions:** confirm which pgvector version is available, and that `CREATE EXTENSION vector`
  in migration 0001 works, or adapt it to Supabase's `extensions` schema.
- **Backups:** confirm daily backups. Point-in-time recovery may be a paid add-on and is needed
  once the credit ledger (P06) holds real money. Run a restore drill (P12).
- **Environments:** use separate Supabase projects for staging and production. Never connect a
  local machine with production credentials.

## Unverified assumptions (release blockers per handouts §1, §18)

- Cloud credit amounts and eligibility; Supabase plan, price and pgvector version.
- Cross-border data transfer and privacy obligations under applicable Vietnamese law for user
  scripts, likeness and voice data processed outside Vietnam.
- R2 jurisdiction and location hints for private assets.
- Legal entity and payment-merchant eligibility (affects SePay/MoMo/VNPAY onboarding).

## Consequence

P00–P11 proceed entirely on the local Compose stack with mocks. Before P12, the owner confirms or
amends this ADR and approves a budget; only then is any infrastructure created.

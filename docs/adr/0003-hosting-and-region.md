# ADR 0003 — Hosting and data region (proposed, not provisioned)

- Status: **Proposed — awaiting owner confirmation.** Nothing has been provisioned or paid for.
- Date: 2026-12-06
- Phase: P00 (record only); provisioning happens at P12 after approval.

## Proposal (from handouts.md §1–2)

- Region: Singapore for compute and data (closest major region to Vietnamese users).
- Compute: AWS Lightsail Singapore CPU host(s), Docker Compose, Nginx behind Cloudflare WAF/CDN
  with origin lockdown. Two independent hosts plus an external load balancer for any HA claim. No
  Kubernetes initially; move to ECS/ALB and managed queues only if load warrants it.
- Database: managed PostgreSQL with pgvector (Supabase, Singapore, if available).
- Object storage: private Cloudflare R2 bucket; delivery only through short-lived signed URLs.
- Redis: two separate private instances (cache and broker) with TLS and ACLs.
- GPU: none always-on. Optional NVIDIA NIM or partner inference only, behind the provider gateway.

## Unverified assumptions (release blockers per handouts §1, §18)

- Cloud credit amounts and eligibility; Supabase Singapore availability and pgvector version.
- Cross-border data transfer and privacy obligations under applicable Vietnamese law for user
  scripts, likeness and voice data processed outside Vietnam.
- R2 jurisdiction and location hints for private assets.
- Legal entity and payment-merchant eligibility (affects SePay/MoMo/VNPAY onboarding).

## Consequence

P00–P11 proceed entirely on the local Compose stack with mocks. Before P12, the owner confirms or
amends this ADR and approves a budget; only then is any infrastructure created.

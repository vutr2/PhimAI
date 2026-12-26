# ADR 0015: Film pricing, credit packages and gift credits

- Status: Accepted for development (owner decisions 2026-12-25). The cost
  figures are estimates; they must be replaced with measured costs before real sales (P13).
- Date: 2026-12-26
- Phase: before P08 (it changes the P06 catalog, ADR 0013)

## Context

- The owner chose ElevenLabs as the real provider and holds a grant of 30 million ElevenLabs
  credits that **expires one year after it was granted**. The owner left the per-film price to
  engineering, because it depends on provider costs and LLM tokens.
- ElevenLabs offers, through its API, text to speech, sound effects, music, and image and video
  generation (Veo 3.1, Seedance). This is from the official documentation, read 2026-12-25:
  - text to speech: $0.08 per 1,000 characters (v4, v3, Multilingual v2), or $0.04 (Flash,
    Turbo), according to the
    [API pricing page](https://elevenlabs.io/pricing/api);
  - sound effects $0.12 a minute; music $0.15 a minute;
  - image and video: charged in credits, by model and duration. **No price is published.** The
    API is asynchronous; results are signed URLs that expire after about an hour; a Pro plan or
    above is required; ByteDance models need approval
    ([quickstart](https://elevenlabs.io/docs/eleven-api/guides/cookbooks/image-and-video)).
- Video cost is not published. One third-party source puts an 8-second Veo 3.1 Fast clip at
  7,272 ElevenLabs credits (about 909 a second); Google's direct price is $0.10 a second. This
  is unverified.

## Cost model (estimate, 60-second film, USD 1 = 26,000 VND assumed)

| Part | Cost |
|---|---|
| Video, 60 s, Veo 3.1 Fast 720p | $6–9 |
| LLM planning (Claude Sonnet assumed, up to 2 repairs) | $0.06–0.20 |
| 6 keyframes | about $0.25 |
| Speech and ambience | about $0.20 |
| **Total** | **$7–10, about 31 credits per second of film** |

Video is almost the whole cost; LLM tokens are negligible. In ElevenLabs credits a 60-second
film is about 61,000, so the grant covers about 490 such films, worth about $2,400.

## Decision

### Prices (catalog `2026.12-v2`)

- Preproduction stays at **40 credits**.
- Production is **per second of finished film**:

  | Line | Credits per second |
  |---|---|
  | Video | 38 |
  | Images | 4 |
  | Voice (voiced films only) | 3 |
  | Sound and music | 2 |
  | Editing and subtitles | 3 |
  | **Total** | **50** (47 without voice) |

  The 10% retry reserve is held on top and released when unused. A 30-second film costs 1,540
  credits (154,000 VND); a 60-second film costs 3,040 (304,000 VND).
- The price is set from **replacement cost, not the grant**, so it stays profitable when the
  grant ends.

### Packages (1 credit = 100 VND)

| Package | Credits | Bonus | Covers |
|---|---|---|---|
| 50,000 VND | 500 | — | preproduction trials |
| 100,000 VND | 1,100 | +10% | a 20-second film |
| 200,000 VND (highlighted) | 2,400 | +20% | a 30-second film |
| 500,000 VND (new) | 6,500 | +30% | two 60-second films |

- Bonus credits are part of the purchase and never expire. Even at +30%, the effective price
  (about 38 credits a second) stays above the estimated cost (about 31).
- The daily cap rises from 2,000 to **7,000 credits** a user, so a 60-second film can be held.

### Gift credits (migration 0010)

- **Expiry and order of spending:**
  - credits given away expire **90 days** after the grant;
  - they are **spent before purchased credits**, soonest expiry first;
  - purchased credits still never expire.
- **Why gifts expire:** gifts are funded by the grant, which expires. A gift that never expired
  could be spent after the grant is gone, at full cost.
- **Welcome gift:** **800 credits** (one 15-second film), once per account.
- **Budget:** the welcome campaign's budget is **590,000 credits**, about 40% of the grant at the
  estimated cost. It is reviewed each quarter; if spending is slow, gifts can grow.
- **Implementation:**
  - Campaigns live in `promo_campaigns`. Only SECURITY DEFINER functions read or change them, so
    the application cannot raise an amount or a budget. Grants are counted under a row lock, so
    concurrent claims cannot overspend.
  - `phimai_ledger_post` attributes each charge to gift grants first. The balance stays a
    single number, so "balance = ledger sum" still holds.
  - The relay queues `phimai.billing.expire_promos` for users with expired gifts. Expiry removes
    only credits that are not held; a held part is spent by its charge, or expires after the
    hold closes.
  - API: `POST /v1/credits/welcome` (idempotent). The balance shows gift credits and their next
    expiry; packages show their bonus.

## Consequences

- P08 records each ElevenLabs call's credits in `usage_records`, so grant spending can be
  reported monthly against the target (about 2.5 million ElevenLabs credits a month to use the
  grant in time).
- The owner wants a **closed beta** soon after P09 (gift credits only, no sales), so the grant
  is spent while it lasts and costs are measured. Deploying it needs separate owner approval.
- The web mock shows the same packages and bonuses as the server.

## Open items (release blockers)

1. **Video cost:** read the credit cost of a Veo 3.1 Fast 8-second 720p clip in the
   ElevenLabs app, then reprice as a new catalog version.
2. **Grant terms:**
   - the exact expiry date;
   - whether the grant covers the image and video API (if it covers voice only, it pays for
     about 5% of a film);
   - whether it includes the Pro plan;
   - commercial use of the output.
3. **Abuse:** one gift per Descope account. Someone can make several accounts. The budget cap
   bounds the loss; phone verification is a Descope configuration decision.
4. **Terms of sale:** the 90-day expiry of gifts must be stated in the terms and in the Studio.
5. **Vietnamese voices:** which ElevenLabs models speak Vietnamese well, verified before choosing
   the voice model.

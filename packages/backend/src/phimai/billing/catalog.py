"""Server price catalog (ADR 0013, ADR 0015). The only source of prices: clients never send amounts.

Owner decisions (2026-12-20, 2026-12-25):

- 1 credit = 100 VND. Packages of 50,000, 100,000, 200,000 and 500,000 VND. The larger ones add
  bonus credits (10%, 20%, 30%). Bonus credits are part of the purchase: they never expire.
- Purchased credits never expire. Credits given away (the welcome gift) expire after 90 days
  and are spent first (``promo_campaigns``, migration 0010).
- Only delivered results are charged. A system or provider failure releases the hold; an
  uncertain outcome keeps the hold for reconciliation.
- No cash refunds except where the law requires them.
- At most 7,000 credits a day per user (``Settings.user_daily_credit_cap``).

Production is priced **per second of finished film** (ADR 0015): at most 50 credits a second,
plus the 10% retry reserve, which is held and released when unused. The rates come from an
estimated cost of about 31 credits a second (ElevenLabs Veo 3.1 Fast video dominates), which is
**not yet measured**: replace it with the cost shown in the ElevenLabs app before real sales.
A price change is a new ``PRICING_VERSION``, never an edit of a published one: orders and
quotes record the version they were priced with.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from phimai.core.errors import NotFoundError

PRICING_VERSION = "2026.12-v2"
VND_PER_CREDIT = 100
CURRENCY = "VND"
RETRY_RESERVE_PERCENT = 10  # share of a production subtotal held back for bounded retries


@dataclass(frozen=True, slots=True)
class CreditPackage:
    id: str
    price_vnd: int
    credits: int  # credited on payment, bonus included
    bonus_credits: int
    highlight: bool


PACKAGES: tuple[CreditPackage, ...] = (
    CreditPackage("goi-50k", 50_000, 500, 0, highlight=False),
    CreditPackage("goi-100k", 100_000, 1_100, 100, highlight=False),
    CreditPackage("goi-200k", 200_000, 2_400, 400, highlight=True),
    CreditPackage("goi-500k", 500_000, 6_500, 1_500, highlight=False),
)


@dataclass(frozen=True, slots=True)
class OperationRates:
    """Credits per second of finished film (production) and the flat preproduction fee."""

    preproduction_flat: int
    video_per_second: int
    image_per_second: int
    voice_per_second: int
    sound_per_second: int
    render_per_second: int


RATES: dict[str, OperationRates] = {
    PRICING_VERSION: OperationRates(
        preproduction_flat=40,
        video_per_second=38,
        image_per_second=4,
        voice_per_second=3,
        sound_per_second=2,
        render_per_second=3,
    )
}
MAX_FILM_SECONDS = 600

QuoteKind = Literal["preproduction", "production"]


@dataclass(frozen=True, slots=True)
class QuoteLine:
    key: str
    label: str
    detail: str
    credits: int


@dataclass(frozen=True, slots=True)
class PricedQuote:
    kind: QuoteKind
    pricing_version: str
    lines: tuple[QuoteLine, ...]
    retry_reserve: int
    total: int


def package(package_id: str) -> CreditPackage:
    for candidate in PACKAGES:
        if candidate.id == package_id:
            return candidate
    raise NotFoundError("unknown credit package")


def retry_reserve_for(subtotal: int) -> int:
    """10% of the subtotal, rounded down to a multiple of 10 (same rule as the web mock)."""
    if subtotal < 0:
        raise ValueError("subtotal must be non-negative")
    return (subtotal * RETRY_RESERVE_PERCENT // 100) // 10 * 10


def price_preproduction(version: str = PRICING_VERSION) -> PricedQuote:
    rates = _rates(version)
    lines = (QuoteLine("preproduction", "Tiền kỳ", "Kịch bản, nhân vật, storyboard",
                       rates.preproduction_flat),)  # fmt: skip
    return PricedQuote("preproduction", version, lines, 0, rates.preproduction_flat)


def price_production(
    *, seconds: int, scenes: int, voice: bool, version: str = PRICING_VERSION
) -> PricedQuote:
    """Per second of finished film; the voice line only when the film is voiced."""
    if not 1 <= seconds <= MAX_FILM_SECONDS or not 1 <= scenes <= 60:
        raise ValueError(f"seconds must be 1..{MAX_FILM_SECONDS} and scenes 1..60")
    rates = _rates(version)
    lines = [
        QuoteLine("video", "Video", f"{seconds} giây", seconds * rates.video_per_second),
        QuoteLine("image", "Hình ảnh", f"{scenes} cảnh", seconds * rates.image_per_second),
    ]
    if voice:
        lines.append(QuoteLine("voice", "Lồng tiếng", "", seconds * rates.voice_per_second))
    lines += [
        QuoteLine("sound", "Âm thanh & nhạc nền", "", seconds * rates.sound_per_second),
        QuoteLine("render", "Dựng phim & phụ đề", "", seconds * rates.render_per_second),
    ]
    subtotal = sum(line.credits for line in lines)
    reserve = retry_reserve_for(subtotal)
    return PricedQuote("production", version, tuple(lines), reserve, subtotal + reserve)


def _rates(version: str) -> OperationRates:
    try:
        return RATES[version]
    except KeyError:
        raise NotFoundError("unknown pricing version") from None

"""Server price catalog (P06, ADR 0013). The only source of prices: clients never send amounts.

Owner decisions (2026-12-20):

- Top-up packages of 50,000, 100,000 and 200,000 VND, at 1 credit = 100 VND, with no bonus.
- Credits never expire.
- Only delivered results are charged. A system or provider failure releases the hold; an
  uncertain outcome keeps the hold for reconciliation.
- No cash refunds except where the law requires them.
- At most 2,000 credits a day per user (``Settings.user_daily_credit_cap``).

Operation rates are **placeholders** until P08 measures real provider costs. They mirror the
web mock (``apps/web/lib/studio/pricing.ts``), so screens and the server agree. A price change
is a new ``PRICING_VERSION``, never an edit of a published one: orders and quotes record the
version they were priced with.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from phimai.core.errors import NotFoundError

PRICING_VERSION = "2026.12-v1"
VND_PER_CREDIT = 100
CURRENCY = "VND"
RETRY_RESERVE_PERCENT = 10  # share of a production subtotal held back for bounded retries


@dataclass(frozen=True, slots=True)
class CreditPackage:
    id: str
    price_vnd: int
    credits: int
    highlight: bool


PACKAGES: tuple[CreditPackage, ...] = (
    CreditPackage("goi-50k", 50_000, 500, highlight=False),
    CreditPackage("goi-100k", 100_000, 1_000, highlight=True),
    CreditPackage("goi-200k", 200_000, 2_000, highlight=False),
)


@dataclass(frozen=True, slots=True)
class OperationRates:
    """Credits per unit. PLACEHOLDER values until P08 (real provider costs not yet measured)."""

    preproduction_flat: int
    image_per_scene: int
    video_per_scene: int
    voice_per_character: int
    sound_flat: int
    render_flat: int


RATES: dict[str, OperationRates] = {
    PRICING_VERSION: OperationRates(
        preproduction_flat=40,
        image_per_scene=40,
        video_per_scene=60,
        voice_per_character=60,
        sound_flat=60,
        render_flat=80,
    )
}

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
    *, scenes: int, characters: int, version: str = PRICING_VERSION
) -> PricedQuote:
    if not 1 <= scenes <= 60 or not 0 <= characters <= 20:
        raise ValueError("scenes must be 1..60 and characters 0..20")
    rates = _rates(version)
    lines = (
        QuoteLine("image", "Hình ảnh", f"{scenes} cảnh", scenes * rates.image_per_scene),
        QuoteLine("video", "Video", f"{scenes} cảnh", scenes * rates.video_per_scene),
        QuoteLine(
            "voice", "Lồng tiếng", f"{characters} giọng", characters * rates.voice_per_character
        ),
        QuoteLine("sound", "Âm thanh & nhạc nền", "", rates.sound_flat),
        QuoteLine("render", "Dựng phim & phụ đề", "", rates.render_flat),
    )
    subtotal = sum(line.credits for line in lines)
    reserve = retry_reserve_for(subtotal)
    return PricedQuote("production", version, lines, reserve, subtotal + reserve)


def _rates(version: str) -> OperationRates:
    try:
        return RATES[version]
    except KeyError:
        raise NotFoundError("unknown pricing version") from None

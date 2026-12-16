"""P04 units: canonical text, narrative chunker, token estimate, write policy, provider gate."""

from __future__ import annotations

import itertools
import unicodedata
from uuid import uuid4

import pytest
from pydantic import ValidationError

from phimai.core.errors import ProviderNotEnabledError
from phimai.core.text import normalize_canonical_text
from phimai.memory.schemas import POLICIES, Approval, ContextKind, ContextWrite, Fact, Trust
from phimai.memory.writer import InvalidContextError, _render, _resolve_approval
from phimai.rag.chunker import ChunkingPolicy, chunk_text
from phimai.rag.tokens import estimate_tokens
from phimai.security.gateway import CallKind, ProviderCall, ZeroCostGate

SCRIPT = """Cảnh 1. NỘI - NHÀ MAI - ĐÊM
Mai mở cửa sổ. Gió lạnh tràn vào.

Nội dung bức thư vẫn nằm trên bàn.

CẢNH 2. NGOẠI. ĐƯỜNG PHỐ HÀ NỘI - SÁNG
Minh chạy theo chiếc xe buýt.

Chương cuối là phần khó nhất.
INT. HOUSE - NIGHT
Rain."""


# ---- canonical text ---------------------------------------------------------------------------


def test_canonical_text_is_nfc_with_unix_newlines_and_no_control_chars() -> None:
    decomposed = unicodedata.normalize("NFD", "Cảnh 1\r\nMai  \r\x07nói\t")
    assert normalize_canonical_text(decomposed) == "Cảnh 1\nMai\nnói"
    assert normalize_canonical_text("  \n\t ") == ""


# ---- chunker ----------------------------------------------------------------------------------


def test_scene_headings_split_and_prose_does_not() -> None:
    chunks = chunk_text(SCRIPT)
    assert [c.scene_label for c in chunks] == [
        "Cảnh 1. NỘI - NHÀ MAI - ĐÊM",
        "CẢNH 2. NGOẠI. ĐƯỜNG PHỐ HÀ NỘI - SÁNG",
        "INT. HOUSE - NIGHT",
    ]
    # "Nội dung ..." and "Chương cuối ..." stay inside their scenes.
    assert "Nội dung bức thư" in chunks[0].text
    assert "Chương cuối" in chunks[1].text


@pytest.mark.parametrize(
    "heading",
    ["Chương 3", "CHƯƠNG IV", "Hồi 2", "Màn 1", "Phần 2", "Chapter 7", "ACT II", "Scene 4",
     "NGOẠI \u2013 BỜ BIỂN", "EXT. BEACH - DAY", "Cảnh 12"],
)  # fmt: skip
def test_heading_forms(heading: str) -> None:
    chunks = chunk_text(f"Mở đầu.\n{heading}\nNội dung cảnh.")
    assert [c.scene_label for c in chunks] == [None, heading]


@pytest.mark.parametrize(
    "prose",
    ["Nội dung chính", "Chương cuối cùng", "Hồi ức tuổi thơ", "Internet chậm", "Act like it"],
)
def test_prose_is_not_a_heading(prose: str) -> None:
    assert len(chunk_text(f"Mở đầu.\n{prose} ở đây.")) == 1


def test_offsets_are_exact_and_hashes_deterministic() -> None:
    first, second = chunk_text(SCRIPT), chunk_text(SCRIPT)
    assert first == second
    for chunk in first:
        assert SCRIPT[chunk.char_start : chunk.char_end] == chunk.text
    assert [c.ordinal for c in first] == list(range(len(first)))


def test_long_scene_respects_budget_with_overlap() -> None:
    policy = ChunkingPolicy(target_tokens=120, max_tokens=160, overlap_tokens=30)
    paragraphs = [
        " ".join(f"Đoạn {p} câu {s}: sóng vỗ vào bờ cát trắng." for s in range(12))
        for p in range(15)
    ]
    text = "Cảnh 9. NGOẠI - BIỂN - CHIỀU\n" + "\n\n".join(paragraphs)
    chunks = chunk_text(text, policy)
    assert len(chunks) > 5
    assert {c.scene_label for c in chunks} == {"Cảnh 9. NGOẠI - BIỂN - CHIỀU"}
    for chunk in chunks:
        assert chunk.token_count <= policy.max_tokens
        assert text[chunk.char_start : chunk.char_end] == chunk.text
    overlaps = sum(1 for a, b in itertools.pairwise(chunks) if b.char_start < a.char_end)
    assert overlaps >= len(chunks) // 2
    covered: set[int] = set()
    for chunk in chunks:
        covered.update(range(chunk.char_start, chunk.char_end))
    assert all(i in covered for i, ch in enumerate(text) if not ch.isspace())


def test_unbreakable_text_is_still_split() -> None:
    text = " ".join("chữ" for _ in range(2000))  # one "sentence" far over the budget
    chunks = chunk_text(text, ChunkingPolicy(target_tokens=100, max_tokens=150, overlap_tokens=10))
    assert len(chunks) > 10
    assert all(c.token_count <= 150 for c in chunks)


def test_empty_text_has_no_chunks() -> None:
    assert chunk_text("") == []
    assert chunk_text("   \n  ") == []


def test_policy_bounds() -> None:
    with pytest.raises(ValueError, match="overlap"):
        ChunkingPolicy(target_tokens=100, max_tokens=90)
    with pytest.raises(ValueError, match="overlap"):
        ChunkingPolicy(target_tokens=100, max_tokens=200, overlap_tokens=100)


def test_token_estimate_is_conservative_for_vietnamese() -> None:
    assert estimate_tokens("") == 0
    sentence = "Mai mở cửa sổ và nhìn ra con đường"  # 9 syllables
    assert estimate_tokens(sentence) >= 9


# ---- write policy -----------------------------------------------------------------------------


def write(**fields: object) -> ContextWrite:
    base: dict[str, object] = {"kind": "director_plan", "subject_key": "plan", "body": "Kế hoạch"}
    return ContextWrite.model_validate({**base, **fields})


def test_every_kind_has_a_policy() -> None:
    assert set(POLICIES) == set(ContextKind)
    for kind, policy in POLICIES.items():
        assert policy.trust is (Trust.USER if kind.startswith("user_") else Trust.AGENT)


@pytest.mark.parametrize(
    ("kind", "approved_by", "expected"),
    [
        ("user_prompt", None, (Approval.APPROVED, "owner")),
        ("director_plan", None, (Approval.DRAFT, None)),
        ("director_plan", "verifier", (Approval.APPROVED, "verifier")),
        ("director_plan", "owner", (Approval.APPROVED, "owner")),
        ("producer_scene_summary", "verifier", (Approval.APPROVED, "verifier")),
        ("verifier_facts", "verifier", (Approval.APPROVED, "verifier")),
    ],
)
def test_approval_policy(kind: str, approved_by: str | None, expected: object) -> None:
    w = write(kind=kind, approved_by=approved_by)
    assert _resolve_approval(w, POLICIES[w.kind]) == expected


@pytest.mark.parametrize(
    ("kind", "approved_by"),
    [
        ("verifier_repair_note", "verifier"),  # notes are never canon
        ("producer_asset_metadata", "owner"),
        ("user_prompt", "verifier"),  # an agent cannot speak for the owner
    ],
)
def test_approval_policy_refusals(kind: str, approved_by: str) -> None:
    w = write(kind=kind, approved_by=approved_by)
    with pytest.raises(InvalidContextError):
        _resolve_approval(w, POLICIES[w.kind])


def test_facts_are_rendered_into_searchable_text() -> None:
    w = write(
        kind="verifier_facts",
        body=None,
        facts=[{"subject": "character:mai", "attribute": "hair", "value": "tóc ngắn"}],
    )
    body, facts = _render(w)
    assert body == "character:mai | hair: tóc ngắn"
    assert facts == [{"subject": "character:mai", "attribute": "hair", "value": "tóc ngắn"}]


@pytest.mark.parametrize(
    "body",
    [
        "Kết nối postgresql://phimai:s3cret@db:5432/x",
        "Authorization: Bearer abc.def.ghi",
        "https://r2.example/o?X-Amz-Signature=deadbeef",
    ],
)
def test_credentials_are_refused(body: str) -> None:
    with pytest.raises(InvalidContextError):
        _render(write(body=body))


def test_schema_rejects_unknown_fields_and_bad_shapes() -> None:
    with pytest.raises(ValidationError):
        write(reasoning="hidden chain of thought")
    with pytest.raises(ValidationError):
        write(subject_key="Plan With Spaces")
    with pytest.raises(ValidationError):
        Fact(subject="mai", attribute="hair", value="x")  # subject needs a type prefix
    with pytest.raises(ValidationError):
        write(body="x" * 200_001)


# ---- provider gate ----------------------------------------------------------------------------


async def test_gate_admits_only_the_mock_provider_until_p06() -> None:
    gate = ZeroCostGate()
    call = ProviderCall(uuid4(), uuid4(), uuid4(), "mock", CallKind.EMBEDDING, 10)
    await gate.admit(call)
    with pytest.raises(ProviderNotEnabledError):
        await gate.admit(ProviderCall(uuid4(), uuid4(), uuid4(), "openai", CallKind.EMBEDDING, 1))

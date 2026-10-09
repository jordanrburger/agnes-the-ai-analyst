import re
import string
from collections import Counter
from difflib import SequenceMatcher

# TCRD-233: deterministic dedup guard, run at propose time before a new item
# is accepted. difflib.SequenceMatcher.ratio() and token-Jaccard >= this
# threshold are both treated as "the same fact, reworded" — either signal is
# sufficient. When in doubt this module always says "not a duplicate" — a
# false positive silently discards a real finding, which is worse than a
# duplicate landing in the human triage queue.
DEDUP_NEAR_DUPLICATE_THRESHOLD = 0.9

# difflib.SequenceMatcher.ratio() is noisy on very short strings — skip the
# similarity check below this length and rely on the exact-match check only.
_DEDUP_MIN_TEXT_LENGTH = 20


def _normalize_dedup_text(text: str | None) -> str:
    """Casefold, collapse internal whitespace, strip edge punctuation.

    Deliberately loose — no stemming, no stopword removal — so it stays
    cheap and predictable. Comparing on this normalized form is what makes
    "Always add indexes." and "always add indexes" match as the same fact.
    """
    if not text:
        return ""
    collapsed = re.sub(r"\s+", " ", text.casefold()).strip()
    return collapsed.strip(string.punctuation)


def _dedup_token_jaccard(a: str, b: str) -> float:
    """Jaccard ratio over whitespace-split tokens of two normalized strings."""
    tokens_a, tokens_b = set(a.split()), set(b.split())
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)


def _is_duplicate_content(candidate: str, existing: str) -> bool:
    """True when two normalized content strings describe the same fact.

    1. Exact match — always a duplicate.
    2. Near-duplicate — normalized-token Jaccard OR
       ``difflib.SequenceMatcher`` ratio >= ``DEDUP_NEAR_DUPLICATE_THRESHOLD``.
    """
    if not candidate or not existing:
        return False
    if candidate == existing:
        return True
    if len(candidate) < _DEDUP_MIN_TEXT_LENGTH or len(existing) < _DEDUP_MIN_TEXT_LENGTH:
        return False
    if _dedup_token_jaccard(candidate, existing) >= DEDUP_NEAR_DUPLICATE_THRESHOLD:
        return True
    return SequenceMatcher(None, candidate, existing).ratio() >= DEDUP_NEAR_DUPLICATE_THRESHOLD


def _find_duplicate_in_category(
    content: str,
    category: str | None,
    catalog_items: dict[str, dict],
) -> str | None:
    """Return the id of a same-category catalog item that ``content``
    duplicates, or ``None``.

    ``catalog_items`` is the ``knowledge.json`` ``items`` dict as loaded —
    it holds BOTH already-approved items and items still ``status="pending"``
    (a suggestion still sitting in the triage queue), so comparing against
    it catches a duplicate of either. The comparison set is filtered to
    ``category`` only: cheap (no cross-category scan on a big catalog) and
    more accurate (unrelated facts in different categories routinely share
    generic wording that would otherwise false-positive).
    """
    normalized_candidate = _normalize_dedup_text(content)
    if not normalized_candidate:
        return None
    for item_id, item in catalog_items.items():
        if item.get("category") != category:
            continue
        normalized_existing = _normalize_dedup_text(item.get("content"))
        if _is_duplicate_content(normalized_candidate, normalized_existing):
            return item_id
    return None


_NEGATION_WORDS = frozenset({"not", "no", "never", "without", "none", "nobody", "nothing", "neither", "nor"})
_TOKEN_PATTERN = re.compile(r"[a-z]+|\d+(?:[.,]\d+)*")
_CAN_NOT_PATTERN = re.compile(r"\bcan(?:'t|not)\b")
_WONT_PATTERN = re.compile(r"\bwon't\b")
_CONTRACTED_NOT_PATTERN = re.compile(r"\b([a-z]+)n't\b")
_CLAUSE_BOUNDARY_PATTERN = re.compile(r"[;:.!?]\s+|,\s+|\s+(?:and|but|while|whereas)\s+")
_DOT_THOUSANDS_PATTERN = re.compile(r"\d{1,3}(?:\.\d{3})+")
_COMMA_THOUSANDS_PATTERN = re.compile(r"\d{1,3}(?:,\d{3})+")
_MAX_DIFF_TOKENS = 400


def _normalize_number(token: str) -> str:
    if "." in token and "," in token:
        decimal = "." if token.rfind(".") > token.rfind(",") else ","
        grouping = "," if decimal == "." else "."
        token = token.replace(grouping, "").replace(decimal, ".")
    elif _DOT_THOUSANDS_PATTERN.fullmatch(token) or _COMMA_THOUSANDS_PATTERN.fullmatch(token):
        return token.replace(".", "").replace(",", "")
    else:
        token = token.replace(",", ".")
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token


def _normalize_token(token: str) -> str:
    return _normalize_number(token) if token[0].isdigit() else token


def _tokens(normalized: str) -> list[str]:
    expanded = normalized.replace("\u2019", "'")
    expanded = _CAN_NOT_PATTERN.sub("can not", expanded)
    expanded = _WONT_PATTERN.sub("will not", expanded)
    expanded = _CONTRACTED_NOT_PATTERN.sub(r"\1 not", expanded)
    return [_normalize_token(token) for token in _TOKEN_PATTERN.findall(expanded)]


def _changed_tokens(candidate: list[str], existing: list[str]) -> list[str]:
    changed: list[str] = []
    matcher = SequenceMatcher(None, candidate, existing, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            changed.extend(candidate[i1:i2])
            changed.extend(existing[j1:j2])
    return changed


def _unbounded_reasons(candidate: list[str], existing: list[str]) -> set[str]:
    if candidate == existing:
        return set()
    differing = (Counter(candidate) - Counter(existing)) + (Counter(existing) - Counter(candidate))
    return _signal_reasons(list(differing)) or _signal_reasons(candidate + existing)


def _chunk_reasons(candidate: list[str], existing: list[str]) -> set[str]:
    if len(candidate) > _MAX_DIFF_TOKENS or len(existing) > _MAX_DIFF_TOKENS:
        return _unbounded_reasons(candidate, existing)
    return _signal_reasons(_changed_tokens(candidate, existing))


def _long_text_reasons(candidate_clauses: list[list[str]], existing_clauses: list[list[str]]) -> set[str]:
    candidate_keys = [tuple(clause) for clause in candidate_clauses]
    existing_keys = [tuple(clause) for clause in existing_clauses]
    if len(candidate_keys) > _MAX_DIFF_TOKENS or len(existing_keys) > _MAX_DIFF_TOKENS:
        return _unbounded_reasons(
            [token for clause in candidate_keys for token in clause],
            [token for clause in existing_keys for token in clause],
        )
    reasons: set[str] = set()
    matcher = SequenceMatcher(None, candidate_keys, existing_keys, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            reasons |= _chunk_reasons(
                [token for clause in candidate_keys[i1:i2] for token in clause],
                [token for clause in existing_keys[j1:j2] for token in clause],
            )
    return reasons


def _clause_tokens(normalized: str) -> list[list[str]]:
    clauses = (_tokens(clause) for clause in _CLAUSE_BOUNDARY_PATTERN.split(normalized))
    return [tokens for tokens in clauses if tokens]


def _is_signal(token: str) -> bool:
    return token in _NEGATION_WORDS or token[0].isdigit()


def _signal_reasons(tokens: list[str]) -> set[str]:
    reasons: set[str] = set()
    for token in tokens:
        if token in _NEGATION_WORDS:
            reasons.add("negation")
        elif token[0].isdigit():
            reasons.add("numeric_change")
    return reasons


def _clause_signal_reasons(candidate_clauses: list[list[str]], existing_clauses: list[list[str]]) -> set[str]:
    if len(candidate_clauses) != len(existing_clauses):
        return set()
    reasons: set[str] = set()
    for candidate_clause, existing_clause in zip(candidate_clauses, existing_clauses):
        candidate_signals = Counter(filter(_is_signal, candidate_clause))
        existing_signals = Counter(filter(_is_signal, existing_clause))
        reasons |= _signal_reasons(
            list((candidate_signals - existing_signals) + (existing_signals - candidate_signals))
        )
    return reasons


def _contradiction_reasons(candidate: str, existing: str) -> list[str]:
    normalized_candidate = _normalize_dedup_text(candidate)
    normalized_existing = _normalize_dedup_text(existing)
    if not normalized_candidate or not normalized_existing:
        return []
    candidate_clauses = _clause_tokens(normalized_candidate)
    existing_clauses = _clause_tokens(normalized_existing)
    if Counter(map(tuple, candidate_clauses)) == Counter(map(tuple, existing_clauses)):
        return []
    candidate_tokens = _tokens(normalized_candidate)
    existing_tokens = _tokens(normalized_existing)
    if len(candidate_tokens) > _MAX_DIFF_TOKENS or len(existing_tokens) > _MAX_DIFF_TOKENS:
        reasons = _long_text_reasons(candidate_clauses, existing_clauses)
    else:
        reasons = _signal_reasons(_changed_tokens(candidate_tokens, existing_tokens))
    reasons |= _clause_signal_reasons(candidate_clauses, existing_clauses)
    return [reason for reason in ("negation", "numeric_change") if reason in reasons]


def _find_duplicate_or_contradictions(
    content: str,
    category: str | None,
    catalog_items: dict[str, dict],
) -> tuple[str | None, list[tuple[str, list[str]]]]:
    normalized_candidate = _normalize_dedup_text(content)
    if not normalized_candidate:
        return None, []
    contradictions: list[tuple[str, list[str]]] = []
    for item_id, item in catalog_items.items():
        if item.get("category") != category:
            continue
        existing_content = item.get("content")
        if not _is_duplicate_content(normalized_candidate, _normalize_dedup_text(existing_content)):
            continue
        reasons = _contradiction_reasons(content, existing_content)
        if not reasons:
            return item_id, []
        contradictions.append((item_id, reasons))
    return None, contradictions

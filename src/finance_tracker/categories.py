"""Category keys, MCC mapping and merchant rules."""

import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

INTERNAL = "internal"
INCOME = "income"
OTHER = "other"
TRANSFERS_OUT = "transfers_out"

MCC_CATEGORIES: dict[str, tuple[int | range, ...]] = {
    "groceries": (5300, 5411, 5422, 5441, 5451, 5462, 5499, 5921),
    "cafes_restaurants": (range(5811, 5815),),
    "transport": (4111, 4121, 4131, 4784, 7523),
    "car_fuel": (5541, 5542, 5552, 5983),
    "health": (4119, 5122, 5912, 5975, 5976, 8011, 8021, range(8031, 8100)),
    "home": (
        1520,
        1711,
        1731,
        1740,
        1750,
        1761,
        1771,
        1799,
        5045,
        5200,
        5211,
        5231,
        5251,
        5261,
        range(5712, 5723),
        5732,
        7622,
        7623,
        7629,
        7641,
    ),
    "utilities_telecom": (4812, 4813, 4814, 4816, 4900),
    "clothing": (5137, 5139, 5611, 5621, 5631, 5641, 5651, 5655, 5661, 5681, 5691, 5697, 5698, 5699, 5948),
    "shopping": (5262, 5310, 5311, 5331, 5399, 5941, 5943, 5944, 5964, 5977, 5992, 5999),
    "subscriptions_digital": (4899, 5734, range(5815, 5819), 5968, 7372),
    "entertainment": (5735, 5945, 7829, 7832, 7841, 7911, 7922, 7929, 7932, 7933, 7941, range(7991, 8000)),
    "education": (5942, 8211, 8220, 8241, 8244, 8249, 8299, 8351),
    "travel": (range(3000, 4000), 4112, 4411, 4511, 4582, 4722, 7011, 7012, 7032, 7033, 7512, 7513),
    "cash_withdrawal": (6010, 6011),
    "fees": (9211, 9222, 9311, 9399),
    TRANSFERS_OUT: (4829, 6012, range(6536, 6539)),
}

RULE_CATEGORIES = frozenset(MCC_CATEGORIES) | {INCOME, OTHER}

_CATEGORY_BY_MCC = {
    mcc: category
    for category, codes in MCC_CATEGORIES.items()
    for code in codes
    for mcc in (code if isinstance(code, range) else (code,))
}


class RulesError(Exception):
    """The merchant rules file is invalid."""


@dataclass(frozen=True)
class MerchantRule:
    pattern: re.Pattern[str]
    category: str


def load_rules(path: Path | None) -> list[MerchantRule]:
    if path is None:
        return []
    try:
        # utf-8-sig: Notepad may save the file with a BOM.
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        return [_parse_rule(rule) for rule in data.get("rules", [])]
    except (OSError, ValueError, re.error) as exc:
        raise RulesError(f"Cannot read category rules from {path}: {exc}") from exc


def _parse_rule(rule: dict[str, str]) -> MerchantRule:
    category = rule.get("category")
    if category not in RULE_CATEGORIES:
        raise ValueError(f"unknown category in rule {rule}")
    if ("contains" in rule) == ("regex" in rule):
        raise ValueError(f"rule must have either `contains` or `regex`: {rule}")
    pattern = rule["regex"] if "regex" in rule else re.escape(rule["contains"])
    if not pattern:
        raise ValueError(f"empty pattern in rule {rule}")
    return MerchantRule(re.compile(pattern, re.IGNORECASE), category)


def categorize(description: str, mcc: int | None, amount: int, rules: Sequence[MerchantRule]) -> str:
    """Pick a category by merchant rule, then MCC. Internal transfers are handled by the caller."""
    for rule in rules:
        if rule.pattern.search(description):
            return rule.category
    if amount > 0:
        return INCOME
    return _CATEGORY_BY_MCC.get(mcc, OTHER)

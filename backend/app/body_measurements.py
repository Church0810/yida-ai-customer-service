"""Lexical body measurements shared by routing and parsing; no item association."""
import re

WEIGHT_UNITS = r'kg|公斤|千克|斤'
NUMBER = re.compile(
    r'(?<![\d.A-Za-z_¥￥零〇一二两三四五六七八九十百千万-])(?P<value>[12]米\d{1,2}|[一二]米[零〇一二两三四五六七八九]{1,2}|'
    r'\d+(?:\.\d+)?|[三四五六七八九一二两]十[零〇一二两三四五六七八九]?)'
    rf'(?![\d.零〇一二两三四五六七八九十百千万])(?:\s*(?P<unit>cm|厘米|{WEIGHT_UNITS}))?(?![A-Za-z\d])', re.I)
MONEY = re.compile(r'元|[¥￥]|价格')
DIGITS = dict(zip('零〇一二两三四五六七八九', [0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9]))


def numeric(value):
    if '米' in value:
        whole, fraction = value.split('米')
        whole = int(whole) if whole.isdigit() else DIGITS[whole]
        tail = fraction if fraction.isdigit() else ''.join(str(DIGITS[c]) for c in fraction)
        return whole * 100 + int(tail) * (10 if len(tail) == 1 else 1)
    if '十' in value:
        tens, ones = value.split('十')
        return DIGITS[tens] * 10 + (DIGITS[ones] if ones else 0)
    return float(value)


def measurement_tokens(text):
    if MONEY.search(text):
        return []
    return [(match, numeric(match['value'])) for match in NUMBER.finditer(text)]


def unit_of(match):
    return (match['unit'] or '').lower()


def kilograms(value, unit):
    return value / 2 if unit == '斤' else value


def body_pairs(text):
    tokens = measurement_tokens(text)
    for (first, height), (second, weight) in zip(tokens, tokens[1:]):
        if (150 <= height <= 220 and 30 <= kilograms(weight, unit_of(second)) <= 150
                and unit_of(first) not in WEIGHT_UNITS.split('|')
                and unit_of(second) not in ('cm', '厘米')
                and re.fullmatch(r'[\s/,，、]+', text[first.end():second.start()])):
            yield (height, unit_of(first)), (weight, unit_of(second))


def has_body_pair(text):
    return next(body_pairs(text), None) is not None

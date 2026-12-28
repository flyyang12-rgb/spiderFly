"""Synthetic project rules for a two-day sales repair. Amounts are integer cents."""
from dataclasses import dataclass
from datetime import date, timedelta

SHOPS = ('配饰', '分销', '甲店', '乙店')
ALLOW_CREATE = frozenset(SHOPS[:2])


@dataclass(frozen=True)
class Row:
    day: date
    shop: str
    income: int
    payment: int | None

    @property
    def key(self):
        return self.day, self.shop


def index(rows):
    result = {row.key: row for row in rows}
    if len(result) != len(rows):
        raise ValueError('同日同店记录不唯一')
    return result


def missing(batch, source, before):
    """Only the two specified stores can use the sales report for both fields."""
    income_day, payment_day = batch - timedelta(days=1), batch - timedelta(days=2)
    expected = {(day, shop) for day in (income_day, payment_day) for shop in SHOPS}
    if set(source) != expected:
        raise ValueError('源报表日期或店铺不完整')
    current = index(before)
    additions = []
    for day, shop in sorted(expected):
        key = day, shop
        income, shipped, refunded = source[key]
        row = current.get(key)
        if day == income_day:
            if not row or row.income != income:
                raise ValueError('收入不一致')
        elif not row:
            if shop not in ALLOW_CREATE or shipped != income:
                raise ValueError('不允许补建这条记录')
            additions.append(Row(day, shop, shipped, shipped - refunded))
        elif row.payment != shipped - refunded:
            raise ValueError('已有回款与报表冲突')
    return additions


def verify(batch, source, before, after):
    changes = missing(batch, source, before)
    if index(after) != index([*before, *changes]) or missing(batch, source, after):
        raise ValueError('未补齐或发生越界修改')
    return f'收入 4/4，回款 4/4，新增 {len(changes)} 行'

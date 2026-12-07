"""Plano de leitura de 1 ano: Antigo Testamento e Novo Testamento em paralelo, sem texto bíblico."""
from functools import lru_cache

from .bible import BIBLE_BOOKS

PLAN_DAYS = 365
_OT_BOOKS = 39


def _chapters(books):
    return [(slug, name, chapter) for slug, name, count in books for chapter in range(1, count + 1)]


@lru_cache(maxsize=1)
def _plan():
    old = _chapters(BIBLE_BOOKS[:_OT_BOOKS])
    new = _chapters(BIBLE_BOOKS[_OT_BOOKS:])
    days = []
    for day in range(PLAN_DAYS):
        chunk = (old[day * len(old) // PLAN_DAYS:(day + 1) * len(old) // PLAN_DAYS]
                 + new[day * len(new) // PLAN_DAYS:(day + 1) * len(new) // PLAN_DAYS])
        readings = []
        for slug, name, chapter in chunk:
            if readings and readings[-1]['book'] == slug and readings[-1]['end'] == chapter - 1:
                readings[-1]['end'] = chapter
            else:
                readings.append({'book': slug, 'name': name, 'start': chapter, 'end': chapter})
        for item in readings:
            span = str(item['start']) if item['start'] == item['end'] else f"{item['start']}–{item['end']}"
            item['label'] = f"{item['name']} {span}"
        days.append(tuple(readings))
    return tuple(days)


def day_readings(day):
    """Leituras do dia 1..365 (lista de dicts com book, name, start, end, label)."""
    if not 1 <= day <= PLAN_DAYS:
        raise ValueError(f'Dia fora do plano: {day}')
    return [dict(item) for item in _plan()[day - 1]]


def next_open_day(done_days):
    """Primeiro dia ainda não concluído (PLAN_DAYS + 1 quando tudo foi lido)."""
    done = set(done_days)
    return next((day for day in range(1, PLAN_DAYS + 1) if day not in done), PLAN_DAYS + 1)

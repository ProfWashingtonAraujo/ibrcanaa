"""Dados do portal do membro: programação da semana e aniversariantes."""
from collections import defaultdict
from datetime import datetime, time, timedelta

from django.db.models import Q
from django.utils import timezone

from .models import Event, Member

# Programação fixa da igreja. `hour`/`minute` permitem ordenar e esconder o item
# fixo quando um evento cadastrado na agenda cai no mesmo horário.
SERVICE_SCHEDULE = [
    {'weekday': 6, 'day': 'Domingo', 'short': 'Dom', 'name': 'EBD', 'time': '9h', 'hour': 9, 'minute': 0},
    {'weekday': 6, 'day': 'Domingo', 'short': 'Dom', 'name': 'Culto', 'time': '18h', 'hour': 18, 'minute': 0},
    {'weekday': 2, 'day': 'Quarta-feira', 'short': 'Qua', 'name': 'Culto de oração', 'time': '19h', 'hour': 19, 'minute': 0},
    {'weekday': 4, 'day': 'Sexta-feira', 'short': 'Sex', 'name': 'EBEC', 'time': '19h', 'hour': 19, 'minute': 0},
    {'weekday': 5, 'day': 'Sábado', 'short': 'Sáb', 'name': 'Mocidade', 'time': '19h', 'hour': 19, 'minute': 0},
]

WEEKDAY_NAMES = ['Segunda-feira', 'Terça-feira', 'Quarta-feira', 'Quinta-feira', 'Sexta-feira', 'Sábado', 'Domingo']
BIRTHDAY_STATUSES = (Member.Status.ACTIVE, Member.Status.LEADERSHIP, Member.Status.NEW)


def format_hour(hour, minute=0):
    return f'{hour}h' if not minute else f'{hour}h{minute:02d}'


def day_label(day, today):
    offset = (day - today).days
    if offset == 0:
        return 'Hoje'
    if offset == 1:
        return 'Amanhã'
    return WEEKDAY_NAMES[day.weekday()]


def week_program(today, days=7):
    """Os próximos `days` dias (a partir de hoje) com cultos fixos e eventos da agenda, em ordem de horário."""
    start = timezone.make_aware(datetime.combine(today, time.min))
    events = Event.objects.filter(starts_at__gte=start, starts_at__lt=start + timedelta(days=days)).order_by('starts_at')
    special_by_day = defaultdict(list)
    for event in events:
        local = timezone.localtime(event.starts_at)
        special_by_day[local.date()].append((local, event))

    week = []
    for offset in range(days):
        day = today + timedelta(days=offset)
        special = special_by_day[day]
        taken = {(local.hour, local.minute) for local, _event in special}
        items = [
            {'sort': (item['hour'], item['minute']), 'time': item['time'], 'name': item['name'], 'where': '', 'special': False}
            for item in SERVICE_SCHEDULE
            if item['weekday'] == day.weekday() and (item['hour'], item['minute']) not in taken
        ]
        items += [
            {'sort': (local.hour, local.minute), 'time': format_hour(local.hour, local.minute),
             'name': event.title, 'where': event.location, 'special': True}
            for local, event in special
        ]
        items.sort(key=lambda item: item['sort'])
        week.append({
            'date': day,
            'label': day_label(day, today),
            'weekday': WEEKDAY_NAMES[day.weekday()],
            'is_today': offset == 0,
            'items': items,
        })
    return week


def birthdays(today, days=7):
    """Aniversariantes de hoje e dos próximos dias. Quem nasceu em 29/02 comemora em 28/02 nos anos não bissextos."""
    wanted = {}
    for offset in range(days):
        day = today + timedelta(days=offset)
        wanted[(day.month, day.day)] = day
    query = Q()
    for month, day in wanted:
        query |= Q(birth_date__month=month, birth_date__day=day)
    leap_fix = (2, 28) in wanted and not (today.year % 4 == 0 and (today.year % 100 != 0 or today.year % 400 == 0))
    if leap_fix:
        query |= Q(birth_date__month=2, birth_date__day=29)

    people = defaultdict(list)
    for member in Member.objects.filter(query, status__in=BIRTHDAY_STATUSES).order_by('name'):
        key = (member.birth_date.month, member.birth_date.day)
        if leap_fix and key == (2, 29):
            key = (2, 28)
        if key in wanted:
            people[wanted[key]].append(member)

    ordered = [
        {'date': day, 'label': day_label(day, today), 'members': members}
        for day, members in sorted(people.items())
    ]
    return {
        'today': next((entry['members'] for entry in ordered if entry['date'] == today), []),
        'upcoming': [entry for entry in ordered if entry['date'] != today],
    }

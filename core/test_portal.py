from datetime import date, datetime, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import AccessProfile, Event, Member, PastorWord
from .portal import birthdays, week_program

WITHOUT_AXES = override_settings(AUTHENTICATION_BACKENDS=['django.contrib.auth.backends.ModelBackend'])


def make_member(name, birth=None, status=Member.Status.ACTIVE, **extra):
    slug = name.lower().replace(' ', '.')
    return Member.objects.create(name=name, email=f'{slug}@example.com', birth_date=birth, status=status, **extra)


class BirthdaysTests(TestCase):
    TODAY = date(2026, 12, 7)  # segunda-feira

    def test_today_and_upcoming_are_separated_and_ordered(self):
        make_member('Ana Souza', date(1990, 12, 7))
        make_member('Bruno Lima', date(1985, 12, 9))
        make_member('Carla Dias', date(2001, 12, 7))
        make_member('Daniel Rocha', date(1970, 12, 20))  # fora da janela de 7 dias
        result = birthdays(self.TODAY)
        self.assertEqual([m.name for m in result['today']], ['Ana Souza', 'Carla Dias'])
        self.assertEqual([entry['label'] for entry in result['upcoming']], ['Quarta-feira'])
        self.assertEqual(result['upcoming'][0]['members'][0].name, 'Bruno Lima')

    def test_visitors_and_away_members_are_not_listed(self):
        make_member('Visitante Um', date(1990, 12, 7), status=Member.Status.VISITOR)
        make_member('Afastado Dois', date(1990, 12, 7), status=Member.Status.AWAY)
        self.assertEqual(birthdays(self.TODAY), {'today': [], 'upcoming': []})

    def test_members_without_birth_date_are_ignored(self):
        make_member('Sem Data')
        self.assertEqual(birthdays(self.TODAY), {'today': [], 'upcoming': []})

    def test_window_crosses_the_year_boundary(self):
        make_member('Eva Nova', date(1995, 1, 2))
        result = birthdays(date(2026, 12, 30))
        self.assertEqual(result['upcoming'][0]['date'], date(2027, 1, 2))

    def test_leap_day_birthday_is_celebrated_on_feb_28_in_common_years(self):
        make_member('Bissexto Silva', date(2000, 2, 29))
        self.assertEqual([m.name for m in birthdays(date(2027, 2, 28))['today']], ['Bissexto Silva'])
        self.assertEqual([m.name for m in birthdays(date(2028, 2, 29))['today']], ['Bissexto Silva'])
        self.assertEqual(birthdays(date(2028, 2, 28))['today'], [])


class WeekProgramTests(TestCase):
    TODAY = date(2026, 12, 7)  # segunda-feira

    def test_fixed_services_appear_on_their_weekdays(self):
        week = week_program(self.TODAY)
        self.assertEqual(len(week), 7)
        self.assertTrue(week[0]['is_today'])
        self.assertEqual(week[0]['label'], 'Hoje')
        self.assertEqual(week[1]['label'], 'Amanhã')
        by_weekday = {day['weekday']: [i['name'] for i in day['items']] for day in week}
        self.assertEqual(by_weekday['Quarta-feira'], ['Culto de oração'])
        self.assertEqual(by_weekday['Domingo'], ['EBD', 'Culto'])
        self.assertEqual(by_weekday['Segunda-feira'], [])

    def test_calendar_event_is_added_and_replaces_fixed_service_at_same_time(self):
        tz = timezone.get_current_timezone()
        Event.objects.create(title='Culto de Santa Ceia', kind='Culto', location='Templo',
                             starts_at=datetime(2026, 12, 13, 18, 0, tzinfo=tz))
        Event.objects.create(title='Congresso de Jovens', kind='Conferência', location='Salão',
                             starts_at=datetime(2026, 12, 8, 19, 30, tzinfo=tz))
        week = week_program(self.TODAY)
        sunday = next(day for day in week if day['date'] == date(2026, 12, 13))
        self.assertEqual([(i['time'], i['name']) for i in sunday['items']], [('9h', 'EBD'), ('18h', 'Culto de Santa Ceia')])
        tuesday = week[1]
        self.assertEqual([(i['time'], i['name'], i['where']) for i in tuesday['items']], [('19h30', 'Congresso de Jovens', 'Salão')])

    def test_events_outside_the_window_are_ignored(self):
        tz = timezone.get_current_timezone()
        Event.objects.create(title='Muito depois', kind='Culto', location='Templo',
                             starts_at=datetime(2026, 12, 20, 10, 0, tzinfo=tz))
        names = [i['name'] for day in week_program(self.TODAY) for i in day['items']]
        self.assertNotIn('Muito depois', names)


class PastorWordModelTests(TestCase):
    def test_current_is_latest_published_and_ignores_future(self):
        today = date(2026, 12, 7)
        PastorWord.objects.create(text='Antiga', published_on=date(2026, 11, 1))
        PastorWord.objects.create(text='Atual', published_on=date(2026, 12, 6))
        PastorWord.objects.create(text='Futura', published_on=date(2026, 12, 20))
        self.assertEqual(PastorWord.current(today).text, 'Atual')

    def test_current_is_none_without_messages(self):
        self.assertIsNone(PastorWord.current(date(2026, 12, 7)))


@WITHOUT_AXES
class PortalPageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('irma', password='test-pass')
        self.member = make_member('Irma Silva', date(1980, timezone.localdate().month, timezone.localdate().day), user=self.user)
        self.client.login(username='irma', password='test-pass')

    def test_portal_shows_word_week_birthdays_and_own_birthday(self):
        PastorWord.objects.create(title='Descansa', text='Venham a mim todos os cansados.',
                                  verse_reference='Mateus 11:28', author='Pr. João')
        response = self.client.get(reverse('member_portal'))
        self.assertContains(response, 'Palavra do Pastor')
        self.assertContains(response, 'Venham a mim todos os cansados.')
        self.assertContains(response, 'Mateus 11:28')
        self.assertContains(response, 'Pr. João')
        self.assertContains(response, 'Programação da semana')
        self.assertContains(response, 'Aniversariantes')
        self.assertContains(response, 'Irma Silva')  # aniversariante de hoje na lista
        self.assertContains(response, 'Hoje é o seu aniversário')
        self.assertContains(response, 'Bíblia em 1 ano')

    def test_portal_without_word_shows_invitation(self):
        self.assertContains(self.client.get(reverse('member_portal')), 'A próxima mensagem do Pastor aparecerá aqui.')

    def test_long_word_is_collapsible(self):
        PastorWord.objects.create(text=' '.join(['palavra'] * 90))
        response = self.client.get(reverse('member_portal'))
        self.assertContains(response, 'Ler a mensagem completa')

    def test_future_word_is_not_shown(self):
        PastorWord.objects.create(text='Mensagem agendada', published_on=timezone.localdate() + timedelta(days=3))
        self.assertNotContains(self.client.get(reverse('member_portal')), 'Mensagem agendada')

    def test_portal_has_no_contribution_form(self):
        response = self.client.get(reverse('member_portal'))
        self.assertNotContains(response, 'Registrar contribuição')
        self.assertNotContains(response, 'giving-types')


@WITHOUT_AXES
class PastorWordPanelTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('secretaria', password='test-pass', is_staff=True)
        AccessProfile.objects.create(user=self.staff, role=AccessProfile.Role.SECRETARY)
        self.member_user = User.objects.create_user('membro2', password='test-pass')
        AccessProfile.objects.create(user=self.member_user, role=AccessProfile.Role.MEMBER)

    def test_staff_can_create_edit_and_delete(self):
        self.client.login(username='secretaria', password='test-pass')
        response = self.client.post(reverse('pastor_word_create'), {
            'title': 'Paz', 'text': 'A paz do Senhor.', 'verse_reference': 'João 14:27',
            'author': 'Pastor', 'published_on': '2026-12-01',
        })
        self.assertRedirects(response, reverse('institutional_content'))
        word = PastorWord.objects.get()
        self.assertEqual(word.title, 'Paz')
        self.client.post(reverse('pastor_word_edit', args=[word.pk]), {
            'title': 'Paz de Deus', 'text': 'A paz do Senhor.', 'author': 'Pastor', 'published_on': '2026-12-01',
        })
        word.refresh_from_db()
        self.assertEqual(word.title, 'Paz de Deus')
        self.assertContains(self.client.get(reverse('institutional_content')), 'Paz de Deus')
        self.assertEqual(self.client.get(reverse('pastor_word_delete', args=[word.pk])).status_code, 403)
        self.client.post(reverse('pastor_word_delete', args=[word.pk]))
        self.assertFalse(PastorWord.objects.exists())

    def test_regular_member_cannot_manage_words(self):
        self.client.login(username='membro2', password='test-pass')
        self.assertEqual(self.client.get(reverse('pastor_word_create')).status_code, 302)
        self.client.post(reverse('pastor_word_create'), {'text': 'x', 'author': 'a', 'published_on': '2026-12-01'})
        self.assertFalse(PastorWord.objects.exists())

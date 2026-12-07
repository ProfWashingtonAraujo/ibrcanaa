from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import AccessProfile, BibleReadingProgress, Member, PastorWord, ReadingPlanSettings
from .reading_plan import PLAN_DAYS, readers_count, standing

WITHOUT_AXES = override_settings(AUTHENTICATION_BACKENDS=['django.contrib.auth.backends.ModelBackend'])


def days_ago(n):
    return timezone.localdate() - timedelta(days=n)


class PastorWordStalenessTests(TestCase):
    TODAY = date(2026, 12, 20)

    def test_without_messages_it_needs_an_update(self):
        self.assertEqual(PastorWord.staleness(self.TODAY), {'needs_update': True, 'days': None})

    def test_recent_message_does_not_need_an_update(self):
        PastorWord.objects.create(text='x', published_on=date(2026, 12, 17))
        self.assertEqual(PastorWord.staleness(self.TODAY), {'needs_update': False, 'days': 3})

    def test_boundary_is_ten_days(self):
        PastorWord.objects.create(text='x', published_on=date(2026, 12, 10))
        self.assertEqual(PastorWord.staleness(self.TODAY), {'needs_update': False, 'days': 10})
        PastorWord.objects.all().delete()
        PastorWord.objects.create(text='x', published_on=date(2026, 12, 9))
        self.assertEqual(PastorWord.staleness(self.TODAY), {'needs_update': True, 'days': 11})

    def test_scheduled_future_message_does_not_count_as_published(self):
        PastorWord.objects.create(text='futura', published_on=date(2026, 12, 25))
        self.assertEqual(PastorWord.staleness(self.TODAY), {'needs_update': True, 'days': None})


@WITHOUT_AXES
class StaleWordNoticeTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('secretaria2', password='test-pass', is_staff=True)
        AccessProfile.objects.create(user=self.staff, role=AccessProfile.Role.SECRETARY)
        self.client.login(username='secretaria2', password='test-pass')

    def test_dashboard_warns_when_there_is_no_message(self):
        response = self.client.get(reverse('dashboard'))
        self.assertContains(response, 'Nenhuma mensagem publicada')
        self.assertContains(response, reverse('pastor_word_create'))

    def test_dashboard_warns_when_message_is_old(self):
        PastorWord.objects.create(text='antiga', published_on=days_ago(15))
        self.assertContains(self.client.get(reverse('dashboard')), 'Última mensagem há 15 dias')

    def test_dashboard_is_quiet_when_message_is_recent(self):
        PastorWord.objects.create(text='recente', published_on=days_ago(2))
        self.assertNotContains(self.client.get(reverse('dashboard')), 'Última mensagem há')
        self.assertNotContains(self.client.get(reverse('dashboard')), 'Nenhuma mensagem publicada')

    def test_content_page_shows_the_notice_only_when_needed(self):
        self.assertContains(self.client.get(reverse('institutional_content')), 'Ainda não há nenhuma mensagem publicada')
        PastorWord.objects.create(text='recente', published_on=days_ago(1))
        self.assertNotContains(self.client.get(reverse('institutional_content')), 'Ainda não há nenhuma mensagem')


class ChurchDayTests(TestCase):
    def test_church_day_follows_the_start_date(self):
        today = date(2026, 12, 7)
        self.assertIsNone(ReadingPlanSettings(start_date=None).church_day(today))
        self.assertEqual(ReadingPlanSettings(start_date=today).church_day(today), 1)
        self.assertEqual(ReadingPlanSettings(start_date=date(2026, 11, 28)).church_day(today), 10)
        self.assertIsNone(ReadingPlanSettings(start_date=date(2026, 12, 8)).church_day(today))
        self.assertEqual(ReadingPlanSettings(start_date=today - timedelta(days=PLAN_DAYS - 1)).church_day(today), PLAN_DAYS)
        self.assertIsNone(ReadingPlanSettings(start_date=today - timedelta(days=PLAN_DAYS)).church_day(today))

    def test_standing_counts_days_behind(self):
        self.assertEqual(standing([1, 2], 5), {'behind_count': 2, 'first_behind': 3})
        self.assertEqual(standing([1, 2, 3, 4], 5), {'behind_count': 0, 'first_behind': None})
        self.assertEqual(standing([], None), {'behind_count': 0, 'first_behind': None})
        self.assertEqual(standing([], 1), {'behind_count': 0, 'first_behind': None})

    def test_load_is_a_singleton(self):
        self.assertEqual(ReadingPlanSettings.load().pk, ReadingPlanSettings.load().pk)
        self.assertEqual(ReadingPlanSettings.objects.count(), 1)


@WITHOUT_AXES
class CommunityPlanPageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('leitora', password='test-pass')
        Member.objects.create(user=self.user, name='Lia Leitora', email='lia@example.com')
        self.other = User.objects.create_user('segredinho', password='x')
        self.client.login(username='leitora', password='test-pass')

    def start_church_plan(self, days_in=2):
        plan = ReadingPlanSettings.load()
        plan.start_date = days_ago(days_in)
        plan.save()

    def test_without_start_date_the_plan_is_personal(self):
        response = self.client.get(reverse('bible_plan'))
        self.assertEqual(response.context['day'], 1)
        self.assertIsNone(response.context['church_day'])
        self.assertNotContains(response, 'Hoje a igreja lê')
        self.assertContains(response, 'Seja o primeiro a ler este dia.')

    def test_with_start_date_the_plan_opens_on_the_church_day_and_shows_how_far_behind(self):
        self.start_church_plan(days_in=2)  # hoje = dia 3
        response = self.client.get(reverse('bible_plan'))
        self.assertEqual(response.context['day'], 3)
        self.assertTrue(response.context['is_church_day'])
        self.assertEqual(response.context['behind_count'], 2)
        self.assertEqual(response.context['first_behind'], 1)
        self.assertContains(response, 'Hoje a igreja lê este dia.')
        self.assertContains(response, 'Você tem 2 dias para colocar em dia.')

    def test_viewing_another_day_links_back_to_the_church_day(self):
        self.start_church_plan(days_in=4)  # hoje = dia 5
        response = self.client.get(reverse('bible_plan'), {'dia': 2})
        self.assertFalse(response.context['is_church_day'])
        self.assertContains(response, 'Hoje a igreja lê o <a href="?dia=5">dia 5</a>')

    def test_reader_count_is_aggregated_and_never_names_people(self):
        self.start_church_plan(days_in=0)  # hoje = dia 1
        BibleReadingProgress.objects.create(user=self.other, day=1)
        response = self.client.get(reverse('bible_plan'))
        self.assertContains(response, '1 irmão já leu este dia.')
        self.assertNotContains(response, 'segredinho')
        self.client.post(reverse('bible_plan_toggle'), {'day': 1})
        self.assertContains(self.client.get(reverse('bible_plan')), '2 irmãos já leram este dia.')
        self.assertEqual(readers_count(1), 2)

    def test_future_start_date_is_announced_and_plan_stays_personal(self):
        plan = ReadingPlanSettings.load()
        plan.start_date = timezone.localdate() + timedelta(days=5)
        plan.save()
        response = self.client.get(reverse('bible_plan'))
        self.assertEqual(response.context['day'], 1)
        self.assertContains(response, 'A leitura da igreja começa em')

    def test_portal_card_shows_church_day_readers_and_catch_up(self):
        self.start_church_plan(days_in=2)
        BibleReadingProgress.objects.create(user=self.other, day=3)
        response = self.client.get(reverse('member_portal'))
        self.assertContains(response, 'Leitura de hoje da igreja, dia 3 de 365')
        self.assertContains(response, '1 irmão já leu este dia.')
        self.assertContains(response, 'Você tem 2 dias para colocar em dia.')
        self.assertContains(response, f"{reverse('bible_plan')}?dia=1")

    def test_portal_confirms_when_member_read_todays_chapter(self):
        self.start_church_plan(days_in=0)
        BibleReadingProgress.objects.create(user=self.user, day=1)
        response = self.client.get(reverse('member_portal'))
        self.assertContains(response, 'Você leu o dia de hoje.')
        self.assertContains(response, 'Rever a leitura de hoje')
        self.assertNotContains(response, 'para colocar em dia')


@WITHOUT_AXES
class PlanSettingsPanelTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('secretaria3', password='test-pass', is_staff=True)
        AccessProfile.objects.create(user=self.staff, role=AccessProfile.Role.SECRETARY)
        self.member = User.objects.create_user('membro3', password='test-pass')
        AccessProfile.objects.create(user=self.member, role=AccessProfile.Role.MEMBER)

    def test_staff_sets_and_clears_the_start_date(self):
        self.client.login(username='secretaria3', password='test-pass')
        response = self.client.post(reverse('reading_plan_settings'), {'start_date': '2027-01-04'})
        self.assertRedirects(response, reverse('institutional_content'))
        self.assertEqual(ReadingPlanSettings.load().start_date, date(2027, 1, 4))
        self.assertContains(self.client.get(reverse('institutional_content')), 'Início em 04/01/2027')
        self.client.post(reverse('reading_plan_settings'), {'start_date': ''})
        self.assertIsNone(ReadingPlanSettings.load().start_date)

    def test_content_page_reports_progress_of_a_running_plan(self):
        plan = ReadingPlanSettings.load()
        plan.start_date = days_ago(0)
        plan.save()
        BibleReadingProgress.objects.create(user=self.member, day=1)
        self.client.login(username='secretaria3', password='test-pass')
        response = self.client.get(reverse('institutional_content'))
        self.assertContains(response, 'Hoje a igreja lê o dia 1 de 365. 1 irmão já leu este dia.')
        self.assertContains(response, 'Em andamento')

    def test_regular_member_cannot_change_the_plan(self):
        self.client.login(username='membro3', password='test-pass')
        self.client.post(reverse('reading_plan_settings'), {'start_date': '2027-01-04'})
        self.assertIsNone(ReadingPlanSettings.load().start_date)

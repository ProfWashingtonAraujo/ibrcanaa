import json
import tempfile
from datetime import date
from pathlib import Path

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from .bible import BIBLE_BOOKS, find_book, get_daily_verse, parse_reference, search_text
from .models import BibleReadingProgress, BibleVerse
from .reading_plan import PLAN_DAYS, day_readings, next_open_day

WITHOUT_AXES = override_settings(AUTHENTICATION_BACKENDS=['django.contrib.auth.backends.ModelBackend'])


class ReferenceParsingTests(TestCase):
    def test_parses_names_abbreviations_and_ranges(self):
        book, chapter, start, end = parse_reference('Rm 8:28')
        self.assertEqual((book[0], chapter, start, end), ('romanos', 8, 28, 28))
        book, chapter, start, end = parse_reference('1 Coríntios 13:4-7')
        self.assertEqual((book[0], chapter, start, end), ('1-corintios', 13, 4, 7))
        self.assertEqual(parse_reference('joao 3')[0][0], 'joao')
        self.assertIsNone(parse_reference('joao 3')[2])
        self.assertEqual(parse_reference('Salmos 23')[1], 23)

    def test_jo_is_joao_and_jó_is_job(self):
        self.assertEqual(find_book('Jo')[0], 'joao')
        self.assertEqual(find_book('Jó')[0], 'jo')
        self.assertEqual(find_book('Job')[0], 'jo')

    def test_rejects_invalid_references(self):
        self.assertIsNone(parse_reference('joao 99'))
        self.assertIsNone(parse_reference('amor'))
        self.assertIsNone(parse_reference('joao 3:16-2'))
        self.assertIsNone(parse_reference('livroinexistente 1'))


class ReadingPlanTests(TestCase):
    def test_plan_covers_every_chapter_exactly_once(self):
        seen = []
        for day in range(1, PLAN_DAYS + 1):
            readings = day_readings(day)
            self.assertTrue(readings)
            for item in readings:
                seen += [(item['book'], n) for n in range(item['start'], item['end'] + 1)]
        expected = [(slug, n) for slug, _name, count in BIBLE_BOOKS for n in range(1, count + 1)]
        self.assertEqual(sorted(seen), sorted(expected))
        self.assertEqual(len(seen), len(set(seen)))

    def test_next_open_day(self):
        self.assertEqual(next_open_day([]), 1)
        self.assertEqual(next_open_day([1, 2, 4]), 3)
        self.assertEqual(next_open_day(range(1, PLAN_DAYS + 1)), PLAN_DAYS + 1)


class ImportCommandTests(TestCase):
    def _json_file(self, books):
        handle = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8')
        json.dump(books, handle)
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        return handle.name

    def test_imports_csv_with_abbreviations(self):
        handle = tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False, encoding='utf-8')
        handle.write('livro,capitulo,versiculo,texto\nJo,3,16,Porque Deus amou o mundo.\nGn,1,1,No princípio.\n')
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        call_command('import_bible', handle.name, verbosity=0)
        self.assertEqual(BibleVerse.objects.get(book='joao', chapter=3, verse=16).text, 'Porque Deus amou o mundo.')
        self.assertTrue(BibleVerse.objects.filter(book='genesis', chapter=1, verse=1).exists())

    def test_json_with_wrong_structure_is_rejected_and_keeps_current_data(self):
        BibleVerse.objects.create(book='joao', chapter=3, verse=16, text='Antigo.')
        with self.assertRaises(CommandError):
            call_command('import_bible', self._json_file([{'abbrev': 'gn', 'chapters': [['a']]}]), verbosity=0)
        self.assertEqual(BibleVerse.objects.get().text, 'Antigo.')

    def test_json_in_canonical_order_is_imported(self):
        books = [{'abbrev': slug, 'chapters': [['x'] for _ in range(count)]} for slug, _n, count in BIBLE_BOOKS]
        call_command('import_bible', self._json_file(books), verbosity=0)
        self.assertEqual(BibleVerse.objects.count(), sum(count for _s, _n, count in BIBLE_BOOKS))


class DailyVerseTests(TestCase):
    def test_uses_database_text_when_available(self):
        day = date(2026, 8, 12)
        fallback = get_daily_verse(day)
        BibleVerse.objects.create(book='joao', chapter=3, verse=16, text='Texto NAA.')
        from .bible import DAILY_VERSE_REFS
        index = (day.toordinal() - 1) % len(DAILY_VERSE_REFS)
        slug, chapter, verse = DAILY_VERSE_REFS[index]
        BibleVerse.objects.get_or_create(book=slug, chapter=chapter, verse=verse, defaults={'text': 'Texto NAA do dia.'})
        result = get_daily_verse(day)
        self.assertEqual((result['book'], result['chapter'], result['verse']), (slug, chapter, verse))
        self.assertIn('NAA', result['text'])
        self.assertTrue(fallback['text'])

    def test_every_daily_ref_points_to_a_real_chapter(self):
        from .bible import DAILY_VERSE_REFS, get_book
        for slug, chapter, verse in DAILY_VERSE_REFS:
            self.assertTrue(get_book(slug), slug)
            self.assertLessEqual(chapter, get_book(slug)[2], (slug, chapter))
            self.assertGreaterEqual(verse, 1)


@WITHOUT_AXES
class BiblePortalTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('leitor', password='test-pass')
        self.client.login(username='leitor', password='test-pass')
        BibleVerse.objects.create(book='romanos', chapter=8, verse=28, text='Sabemos que todas as coisas cooperam para o bem.')
        BibleVerse.objects.create(book='joao', chapter=3, verse=16, text='Porque Deus amou o mundo.')

    def test_reference_search_redirects_to_reader(self):
        response = self.client.get(reverse('bible_search'), {'q': 'Rm 8:28'})
        self.assertRedirects(response, f"{reverse('bible_reader')}?livro=romanos&capitulo=8#v28", fetch_redirect_response=False)

    def test_word_search_finds_verse_and_ignores_short_terms(self):
        response = self.client.get(reverse('bible_search'), {'q': 'amou mundo'})
        self.assertContains(response, 'João 3:16')
        self.assertEqual(search_text('de a'), [])
        self.assertContains(self.client.get(reverse('bible_search'), {'q': 'inexistentepalavra'}), 'Nada encontrado')

    def test_search_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('bible_search'), {'q': 'amor'}).status_code, 302)

    def test_missing_chapter_shows_friendly_message(self):
        response = self.client.get(reverse('bible_reader'), {'livro': 'genesis', 'capitulo': 1})
        self.assertContains(response, 'ainda não está disponível')

    def test_plan_toggle_marks_and_unmarks_only_own_progress(self):
        other = User.objects.create_user('outro', password='x')
        BibleReadingProgress.objects.create(user=other, day=1)
        self.client.post(reverse('bible_plan_toggle'), {'day': 1})
        self.assertTrue(BibleReadingProgress.objects.filter(user=self.user, day=1).exists())
        page = self.client.get(reverse('bible_plan'))
        self.assertContains(page, 'Dia 2 de 365')
        self.client.post(reverse('bible_plan_toggle'), {'day': 1})
        self.assertFalse(BibleReadingProgress.objects.filter(user=self.user, day=1).exists())
        self.assertTrue(BibleReadingProgress.objects.filter(user=other, day=1).exists())

    def test_plan_rejects_invalid_day_and_get(self):
        self.assertEqual(self.client.post(reverse('bible_plan_toggle'), {'day': 400}).status_code, 403)
        self.assertEqual(self.client.get(reverse('bible_plan_toggle')).status_code, 403)
        self.assertEqual(self.client.get(reverse('bible_plan'), {'dia': 'abc'}).status_code, 200)


class BibleLivreImportTests(TestCase):
    """Importa o arquivo real do repositório (Bíblia Livre, CC BY 3.0 Brasil)."""

    VPL = Path(__file__).resolve().parent.parent / 'data' / 'porbr2018_vpl.txt'

    def test_clean_vpl_text_removes_brackets_and_stray_spaces(self):
        from .management.commands.import_bible import clean_vpl_text
        self.assertEqual(clean_vpl_text('Ele disse: [contigo ] , e basta .'), 'Ele disse: contigo, e basta.')
        self.assertEqual(clean_vpl_text('a  b'), 'a b')

    def test_imports_full_bible_and_every_daily_verse_exists(self):
        from .bible import DAILY_VERSE_REFS
        call_command('import_bible', str(self.VPL), verbosity=0)
        self.assertGreater(BibleVerse.objects.count(), 31000)
        for slug, name, count in BIBLE_BOOKS:
            chapters = set(BibleVerse.objects.filter(book=slug).values_list('chapter', flat=True))
            self.assertEqual(chapters, set(range(1, count + 1)), name)
        for slug, chapter, verse in DAILY_VERSE_REFS:
            self.assertTrue(BibleVerse.objects.filter(book=slug, chapter=chapter, verse=verse).exists(), (slug, chapter, verse))
        self.assertFalse(BibleVerse.objects.filter(text__contains='[').exists())
        self.assertFalse(BibleVerse.objects.filter(text__contains=']').exists())
        self.assertTrue(BibleVerse.objects.get(book='genesis', chapter=1, verse=1).text.startswith('No princípio'))

    def test_se_vazio_keeps_existing_text(self):
        BibleVerse.objects.create(book='joao', chapter=3, verse=16, text='Já existia.')
        call_command('import_bible', str(self.VPL), '--se-vazio', verbosity=0)
        self.assertEqual(BibleVerse.objects.get().text, 'Já existia.')

    @WITHOUT_AXES
    def test_reader_shows_license_credit(self):
        call_command('import_bible', str(self.VPL), verbosity=0)
        User.objects.create_user('leitor2', password='test-pass')
        self.client.login(username='leitor2', password='test-pass')
        response = self.client.get(reverse('bible_reader'), {'livro': 'joao', 'capitulo': 3})
        self.assertContains(response, 'Porque Deus amou o mundo')
        self.assertContains(response, 'Diego Santos, Mario Sérgio e Marco Teles')
        self.assertContains(response, 'creativecommons.org/licenses/by/3.0/br/')


@WITHOUT_AXES
class PlanReadingTextTests(TestCase):
    def setUp(self):
        User.objects.create_user('leitor3', password='test-pass')
        self.client.login(username='leitor3', password='test-pass')
        BibleVerse.objects.create(book='genesis', chapter=1, verse=1, text='No princípio criou Deus os céus e a terra.')
        BibleVerse.objects.create(book='genesis', chapter=2, verse=1, text='Assim foram acabados os céus e a terra.')

    def test_plan_page_shows_the_text_of_the_day(self):
        response = self.client.get(reverse('bible_plan'))
        self.assertContains(response, 'No princípio criou Deus os céus e a terra.')
        self.assertContains(response, 'Assim foram acabados os céus e a terra.')
        self.assertContains(response, 'Gênesis 1')
        self.assertContains(response, 'Marcar como lido')
        self.assertNotContains(response, '✓ Lido')

    def test_done_day_shows_check_and_link_to_next_day(self):
        self.client.post(reverse('bible_plan_toggle'), {'day': 1})
        response = self.client.get(reverse('bible_plan'), {'dia': 1})
        self.assertContains(response, '✓ Lido')
        self.assertContains(response, 'Ir para o dia 2')

    def test_missing_chapter_text_is_explained_not_blank(self):
        response = self.client.get(reverse('bible_plan'), {'dia': 2})
        self.assertContains(response, 'ainda não está disponível')


@WITHOUT_AXES
class PlanNotesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('leitor4', password='test-pass')
        self.client.login(username='leitor4', password='test-pass')
        BibleVerse.objects.create(book='genesis', chapter=1, verse=1, text='No princípio criou Deus os céus e a terra.')

    def test_plan_shows_note_box_and_prompts(self):
        response = self.client.get(reverse('bible_plan'))
        self.assertContains(response, 'Anotar sobre Gênesis 1')
        self.assertContains(response, 'Roteiro de reflexão')
        self.assertContains(response, 'name="day" value="1"')

    def test_note_saved_from_plan_returns_to_plan_and_is_prefilled(self):
        response = self.client.post(reverse('bible_note_save'), {
            'book': 'genesis', 'chapter': 1, 'day': 1, 'content': 'Deus é o criador de tudo.',
        })
        self.assertRedirects(response, f"{reverse('bible_plan')}?dia=1#nota-genesis-1", fetch_redirect_response=False)
        page = self.client.get(reverse('bible_plan'), {'dia': 1})
        self.assertContains(page, 'Deus é o criador de tudo.')
        self.assertContains(page, 'Minha anotação em Gênesis 1')

    def test_note_from_reader_still_returns_to_reader(self):
        response = self.client.post(reverse('bible_note_save'), {'book': 'genesis', 'chapter': 1, 'content': 'x'})
        self.assertRedirects(response, f"{reverse('bible_reader')}?livro=genesis&capitulo=1#anotacao", fetch_redirect_response=False)

    def test_other_users_notes_are_not_shown(self):
        other = User.objects.create_user('outro2', password='x')
        from .models import BibleNote
        BibleNote.objects.create(user=other, reference='Gênesis 1', content='segredo do outro')
        self.assertNotContains(self.client.get(reverse('bible_plan')), 'segredo do outro')

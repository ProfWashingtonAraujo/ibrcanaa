import csv
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.bible import BIBLE_BOOKS, find_book
from core.models import BibleVerse


def _rows_from_json(path):
    """Formato [{"abbrev": "gn", "chapters": [["v1", "v2"], ...]}, ...] na ordem canônica."""
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if len(data) != len(BIBLE_BOOKS):
        raise CommandError(f'O JSON tem {len(data)} livros; esperado {len(BIBLE_BOOKS)}.')
    for (slug, name, expected), book in zip(BIBLE_BOOKS, data):
        chapters = book.get('chapters', [])
        if len(chapters) != expected:
            raise CommandError(f'{name}: {len(chapters)} capítulos no arquivo; esperado {expected}.')
        for chapter_number, verses in enumerate(chapters, start=1):
            for verse_number, text in enumerate(verses, start=1):
                yield slug, chapter_number, verse_number, text


def _rows_from_csv(path):
    """CSV com cabeçalho livro,capitulo,versiculo,texto (livro pode ser nome, slug ou abreviação)."""
    with path.open(encoding='utf-8-sig', newline='') as handle:
        for line, row in enumerate(csv.DictReader(handle), start=2):
            book = find_book(row.get('livro'))
            if not book:
                raise CommandError(f'Linha {line}: livro desconhecido "{row.get("livro")}".')
            yield book[0], int(row['capitulo']), int(row['versiculo']), row['texto']


class Command(BaseCommand):
    help = 'Importa o texto bíblico (JSON por livro/capítulo ou CSV) para o banco, substituindo o conteúdo atual.'

    def add_arguments(self, parser):
        parser.add_argument('arquivo', help='Caminho do arquivo .json ou .csv')

    def handle(self, *args, **options):
        path = Path(options['arquivo'])
        if not path.is_file():
            raise CommandError(f'Arquivo não encontrado: {path}')
        reader = {'.json': _rows_from_json, '.csv': _rows_from_csv}.get(path.suffix.lower())
        if not reader:
            raise CommandError('Use um arquivo .json ou .csv.')
        verses = [
            BibleVerse(book=book, chapter=chapter, verse=verse, text=text.strip())
            for book, chapter, verse, text in reader(path) if text and text.strip()
        ]
        if not verses:
            raise CommandError('Nenhum versículo encontrado no arquivo.')
        with transaction.atomic():
            BibleVerse.objects.all().delete()
            BibleVerse.objects.bulk_create(verses, batch_size=2000)
        self.stdout.write(self.style.SUCCESS(f'{len(verses)} versículos importados de {path.name}.'))

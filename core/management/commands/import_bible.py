import csv
import json
import re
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


# Códigos de livro do formato VPL (eBible.org), na ordem canônica de BIBLE_BOOKS.
VPL_CODES = (
    'GEN EXO LEV NUM DEU JOS JDG RUT 1SA 2SA 1KI 2KI 1CH 2CH EZR NEH EST JOB PSA PRO ECC SOL ISA JER LAM '
    'EZE DAN HOS JOE AMO OBA JON MIC NAH HAB ZEP HAG ZEC MAL MAT MAR LUK JOH ACT ROM 1CO 2CO GAL EPH PHI '
    'COL 1TH 2TH 1TI 2TI TIT PHM HEB JAM 1PE 2PE 1JO 2JO 3JO JUD REV'
).split()
VPL_SLUGS = {code: book[0] for code, book in zip(VPL_CODES, BIBLE_BOOKS)}
_VPL_LINE = re.compile(r'^(\w{3}) (\d+):(\d+)(?: (.*))?$')  # texto vazio = versículo omitido na edição


def clean_vpl_text(text):
    """Remove colchetes (palavras acrescentadas) e espaços soltos antes de pontuação."""
    text = text.replace('[', '').replace(']', '')
    text = re.sub(r'\s+([.,;:!?»”)])', lambda match: match.group(1), text)
    return re.sub(r'\s{2,}', ' ', text).strip()


def _rows_from_vpl(path):
    """Um versículo por linha: 'GEN 1:1 No princípio...' (formato VPL do eBible.org)."""
    for number, line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), start=1):
        if not line.strip():
            continue
        match = _VPL_LINE.match(line)
        if not match or match[1] not in VPL_SLUGS:
            raise CommandError(f'Linha {number}: formato inesperado: {line[:60]!r}')
        yield VPL_SLUGS[match[1]], int(match[2]), int(match[3]), clean_vpl_text(match[4] or '')


def _check_complete(rows):
    """Todo capítulo de todo livro precisa ter ao menos um versículo."""
    found = {(book, chapter) for book, chapter, _verse, _text in rows}
    missing = [f'{name} {chapter}' for slug, name, count in BIBLE_BOOKS
               for chapter in range(1, count + 1) if (slug, chapter) not in found]
    if missing:
        raise CommandError(f'Capítulos ausentes no arquivo: {", ".join(missing[:5])}...')


class Command(BaseCommand):
    help = 'Importa o texto bíblico (VPL .txt, JSON ou CSV) para o banco, substituindo o conteúdo atual.'

    def add_arguments(self, parser):
        parser.add_argument('arquivo', help='Caminho do arquivo .txt (VPL), .json ou .csv')
        parser.add_argument('--se-vazio', action='store_true', help='Não faz nada se o banco já tiver versículos')

    def handle(self, *args, **options):
        path = Path(options['arquivo'])
        if not path.is_file():
            raise CommandError(f'Arquivo não encontrado: {path}')
        if options['se_vazio'] and BibleVerse.objects.exists():
            self.stdout.write('Banco já tem texto bíblico; nada a importar.')
            return
        reader = {'.txt': _rows_from_vpl, '.json': _rows_from_json, '.csv': _rows_from_csv}.get(path.suffix.lower())
        if not reader:
            raise CommandError('Use um arquivo .txt (VPL), .json ou .csv.')
        rows = [row for row in reader(path) if row[3] and row[3].strip()]
        if path.suffix.lower() == '.txt':
            _check_complete(rows)
        verses = [
            BibleVerse(book=book, chapter=chapter, verse=verse, text=text.strip())
            for book, chapter, verse, text in rows
        ]
        if not verses:
            raise CommandError('Nenhum versículo encontrado no arquivo.')
        with transaction.atomic():
            BibleVerse.objects.all().delete()
            BibleVerse.objects.bulk_create(verses, batch_size=2000)
        self.stdout.write(self.style.SUCCESS(f'{len(verses)} versículos importados de {path.name}.'))

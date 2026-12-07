import re
import unicodedata
from datetime import date
from functools import lru_cache


BIBLE_BOOKS = (
    ('genesis', 'Gênesis', 50), ('exodo', 'Êxodo', 40), ('levitico', 'Levítico', 27),
    ('numeros', 'Números', 36), ('deuteronomio', 'Deuteronômio', 34), ('josue', 'Josué', 24),
    ('juizes', 'Juízes', 21), ('rute', 'Rute', 4), ('1-samuel', '1 Samuel', 31),
    ('2-samuel', '2 Samuel', 24), ('1-reis', '1 Reis', 22), ('2-reis', '2 Reis', 25),
    ('1-cronicas', '1 Crônicas', 29), ('2-cronicas', '2 Crônicas', 36), ('esdras', 'Esdras', 10),
    ('neemias', 'Neemias', 13), ('ester', 'Ester', 10), ('jo', 'Jó', 42), ('salmos', 'Salmos', 150),
    ('proverbios', 'Provérbios', 31), ('eclesiastes', 'Eclesiastes', 12), ('cantares', 'Cantares', 8),
    ('isaias', 'Isaías', 66), ('jeremias', 'Jeremias', 52), ('lamentacoes', 'Lamentações', 5),
    ('ezequiel', 'Ezequiel', 48), ('daniel', 'Daniel', 12), ('oseias', 'Oséias', 14), ('joel', 'Joel', 3),
    ('amos', 'Amós', 9), ('obadias', 'Obadias', 1), ('jonas', 'Jonas', 4), ('miqueias', 'Miquéias', 7),
    ('naum', 'Naum', 3), ('habacuque', 'Habacuque', 3), ('sofonias', 'Sofonias', 3),
    ('ageu', 'Ageu', 2), ('zacarias', 'Zacarias', 14), ('malaquias', 'Malaquias', 4),
    ('mateus', 'Mateus', 28), ('marcos', 'Marcos', 16), ('lucas', 'Lucas', 24), ('joao', 'João', 21),
    ('atos', 'Atos', 28), ('romanos', 'Romanos', 16), ('1-corintios', '1 Coríntios', 16),
    ('2-corintios', '2 Coríntios', 13), ('galatas', 'Gálatas', 6), ('efesios', 'Efésios', 6),
    ('filipenses', 'Filipenses', 4), ('colossenses', 'Colossenses', 4),
    ('1-tessalonicenses', '1 Tessalonicenses', 5), ('2-tessalonicenses', '2 Tessalonicenses', 3),
    ('1-timoteo', '1 Timóteo', 6), ('2-timoteo', '2 Timóteo', 4), ('tito', 'Tito', 3),
    ('filemom', 'Filemom', 1), ('hebreus', 'Hebreus', 13), ('tiago', 'Tiago', 5),
    ('1-pedro', '1 Pedro', 5), ('2-pedro', '2 Pedro', 3), ('1-joao', '1 João', 5),
    ('2-joao', '2 João', 1), ('3-joao', '3 João', 1), ('judas', 'Judas', 1), ('apocalipse', 'Apocalipse', 22),
)

DAILY_VERSES = (
    {'reference': 'João 3:16', 'book': 'joao', 'chapter': 3, 'verse': 16, 'text': 'Porque Deus amou o mundo de tal maneira que deu o seu Filho unigênito, para que todo aquele que nele crê não pereça, mas tenha a vida eterna.'},
    {'reference': 'Salmos 23:1', 'book': 'salmos', 'chapter': 23, 'verse': 1, 'text': 'O Senhor é o meu pastor; nada me faltará.'},
    {'reference': 'Filipenses 4:6', 'book': 'filipenses', 'chapter': 4, 'verse': 6, 'text': 'Não andeis ansiosos por coisa alguma; antes em tudo sejam os vossos pedidos conhecidos diante de Deus pela oração e súplica com ações de graças.'},
    {'reference': 'Provérbios 3:5', 'book': 'proverbios', 'chapter': 3, 'verse': 5, 'text': 'Confia no Senhor de todo o teu coração, e não te estribes no teu próprio entendimento.'},
    {'reference': 'Isaías 41:10', 'book': 'isaias', 'chapter': 41, 'verse': 10, 'text': 'Não temas, porque eu sou contigo; não te assombres, porque eu sou teu Deus; eu te fortaleço, e te ajudo, e te sustento com a destra da minha justiça.'},
    {'reference': 'Romanos 8:28', 'book': 'romanos', 'chapter': 8, 'verse': 28, 'text': 'E sabemos que todas as coisas concorrem para o bem daqueles que amam a Deus, daqueles que são chamados segundo o seu propósito.'},
    {'reference': 'Mateus 11:28', 'book': 'mateus', 'chapter': 11, 'verse': 28, 'text': 'Vinde a mim, todos os que estai cansados e oprimidos, e eu vos aliviarei.'},
)



TRANSLATION = {
    'abbr': 'BLIVRE',
    'name': 'Bíblia Livre',
    'short': 'Licença CC BY 3.0 Brasil',
    'note': '© 2018 Diego Santos, Mario Sérgio e Marco Teles. Licença Creative Commons Atribuição 3.0 Brasil. '
            'Texto adaptado: colchetes de palavras acrescentadas removidos.',
    'license_url': 'https://creativecommons.org/licenses/by/3.0/br/',
    'source_url': 'https://ebible.org/porbr2018/',
}

# Referências do versículo do dia. O texto vem do banco (versão importada), não daqui.
DAILY_VERSE_REFS = (
    ('joao', 3, 16), ('salmos', 23, 1), ('filipenses', 4, 6), ('proverbios', 3, 5),
    ('isaias', 41, 10), ('romanos', 8, 28), ('mateus', 11, 28), ('josue', 1, 9),
    ('salmos', 46, 1), ('salmos', 119, 105), ('salmos', 121, 1), ('salmos', 27, 1),
    ('salmos', 37, 4), ('salmos', 34, 8), ('salmos', 91, 1), ('salmos', 100, 4),
    ('salmos', 139, 14), ('proverbios', 16, 3), ('proverbios', 22, 6), ('proverbios', 18, 10),
    ('isaias', 40, 31), ('isaias', 53, 5), ('jeremias', 29, 11), ('jeremias', 33, 3),
    ('lamentacoes', 3, 22), ('miqueias', 6, 8), ('naum', 1, 7), ('sofonias', 3, 17),
    ('mateus', 5, 16), ('mateus', 6, 33), ('mateus', 28, 19), ('mateus', 28, 20),
    ('marcos', 10, 45), ('lucas', 1, 37), ('joao', 1, 12), ('joao', 8, 32),
    ('joao', 10, 10), ('joao', 14, 6), ('joao', 14, 27), ('joao', 15, 5),
    ('joao', 16, 33), ('atos', 1, 8), ('romanos', 5, 8), ('romanos', 6, 23),
    ('romanos', 8, 1), ('romanos', 10, 9), ('romanos', 12, 2), ('1-corintios', 10, 13),
    ('1-corintios', 13, 4), ('2-corintios', 5, 17), ('2-corintios', 12, 9), ('galatas', 2, 20),
    ('galatas', 5, 22), ('efesios', 2, 8), ('efesios', 6, 10), ('filipenses', 4, 13),
    ('filipenses', 4, 19), ('colossenses', 3, 23), ('1-tessalonicenses', 5, 16),
    ('2-timoteo', 1, 7), ('hebreus', 11, 1), ('hebreus', 12, 1), ('hebreus', 13, 8),
    ('tiago', 1, 5), ('tiago', 4, 7), ('1-pedro', 5, 7), ('1-joao', 1, 9), ('1-joao', 4, 19),
    ('apocalipse', 3, 20), ('deuteronomio', 31, 6), ('genesis', 1, 1), ('exodo', 14, 14),
    ('numeros', 6, 24), ('1-cronicas', 16, 34), ('eclesiastes', 3, 1),
)


def get_book(slug):
    return next((book for book in BIBLE_BOOKS if book[0] == slug), None)


def _plain(text):
    text = unicodedata.normalize('NFD', text.lower())
    text = ''.join(ch for ch in text if unicodedata.category(ch) != 'Mn')
    return re.sub(r'[^a-z0-9]', '', text)


_EXTRA_ALIASES = {
    'gn': 'genesis', 'ex': 'exodo', 'lv': 'levitico', 'nm': 'numeros', 'dt': 'deuteronomio',
    'js': 'josue', 'jz': 'juizes', 'rt': 'rute', '1sm': '1-samuel', '2sm': '2-samuel',
    '1rs': '1-reis', '2rs': '2-reis', '1cr': '1-cronicas', '2cr': '2-cronicas', 'ed': 'esdras',
    'ne': 'neemias', 'et': 'ester', 'job': 'jo', 'sl': 'salmos', 'pv': 'proverbios',
    'ec': 'eclesiastes', 'ct': 'cantares', 'cantaresdesalomao': 'cantares', 'is': 'isaias',
    'jr': 'jeremias', 'lm': 'lamentacoes', 'ez': 'ezequiel', 'dn': 'daniel', 'os': 'oseias',
    'jl': 'joel', 'am': 'amos', 'ob': 'obadias', 'jn': 'jonas', 'mq': 'miqueias', 'na': 'naum',
    'hc': 'habacuque', 'sf': 'sofonias', 'ag': 'ageu', 'zc': 'zacarias', 'ml': 'malaquias',
    'mt': 'mateus', 'mc': 'marcos', 'lc': 'lucas', 'jo': 'joao', 'at': 'atos', 'rm': 'romanos',
    '1co': '1-corintios', '2co': '2-corintios', 'gl': 'galatas', 'ef': 'efesios',
    'fp': 'filipenses', 'cl': 'colossenses', '1ts': '1-tessalonicenses', '2ts': '2-tessalonicenses',
    '1tm': '1-timoteo', '2tm': '2-timoteo', 'tt': 'tito', 'fm': 'filemom', 'hb': 'hebreus',
    'tg': 'tiago', '1pe': '1-pedro', '2pe': '2-pedro', '1jo': '1-joao', '2jo': '2-joao',
    '3jo': '3-joao', 'jd': 'judas', 'ap': 'apocalipse',
}


@lru_cache(maxsize=1)
def _alias_map():
    aliases = {}
    for slug, name, _chapters in BIBLE_BOOKS:
        aliases[_plain(name)] = slug
        aliases[_plain(slug)] = slug
    aliases.update(_EXTRA_ALIASES)  # "jo" sem acento é João; "Jó" é tratado em find_book
    return aliases


def find_book(text):
    """Resolve nome, slug ou abreviação digitada pelo usuário para uma entrada de BIBLE_BOOKS."""
    text = (text or '').strip().rstrip('.')
    if text.lower() in {'jó', 'job'}:
        return get_book('jo')
    slug = _alias_map().get(_plain(text))
    return get_book(slug) if slug else None


_REFERENCE_RE = re.compile(
    r'^\s*(?P<book>[1-3]?\s*[^\W\d_][^\d:]*?)\s*(?P<chapter>\d+)'
    r'(?:\s*[:,.]\s*(?P<v1>\d+)(?:\s*-\s*(?P<v2>\d+))?)?\s*$'
)


def parse_reference(query):
    """'Rm 8:28', 'João 3', '1 Co 13:4-7' -> (livro, capítulo, verso_ini, verso_fim) ou None."""
    match = _REFERENCE_RE.match(query or '')
    if not match:
        return None
    book = find_book(match['book'])
    chapter = int(match['chapter'])
    if not book or not 1 <= chapter <= book[2]:
        return None
    start = int(match['v1']) if match['v1'] else None
    end = int(match['v2']) if match['v2'] else start
    if start is not None and end < start:
        return None
    return book, chapter, start, end


def get_chapter(book_slug, chapter):
    from .models import BibleVerse

    verses = list(
        BibleVerse.objects.filter(book=book_slug, chapter=chapter)
        .order_by('verse').values('verse', 'text')
    )
    if not verses:
        return None
    return {'verses': verses, 'translation_name': TRANSLATION['name'], 'translation_note': TRANSLATION['note']}


def get_passage(book_slug, first, last):
    """Capítulos first..last de um livro, em uma consulta: [{'number', 'verses': [{'verse','text'}]}]."""
    from .models import BibleVerse

    chapters = {number: [] for number in range(first, last + 1)}
    rows = BibleVerse.objects.filter(book=book_slug, chapter__range=(first, last)).order_by('chapter', 'verse')
    for row in rows.values('chapter', 'verse', 'text'):
        chapters[row['chapter']].append({'verse': row['verse'], 'text': row['text']})
    return [{'number': number, 'verses': verses} for number, verses in chapters.items()]


def search_text(term, limit=50):
    """Busca por palavras (todas devem aparecer no versículo). Termos com menos de 3 letras são ignorados."""
    from .models import BibleVerse

    words = [word for word in re.split(r'\s+', (term or '').strip()) if len(word) >= 3]
    if not words:
        return []
    query = BibleVerse.objects.all()
    for word in words:
        query = query.filter(text__icontains=word)
    names = {slug: name for slug, name, _ in BIBLE_BOOKS}
    return [
        {'book': row.book, 'chapter': row.chapter, 'verse': row.verse, 'text': row.text,
         'reference': f'{names.get(row.book, row.book)} {row.chapter}:{row.verse}'}
        for row in query.order_by('id')[:limit]
    ]


def get_daily_verse(day=None):
    from .models import BibleVerse

    day = day or date.today()
    index = day.toordinal() - 1
    slug, chapter, verse = DAILY_VERSE_REFS[index % len(DAILY_VERSE_REFS)]
    row = BibleVerse.objects.filter(book=slug, chapter=chapter, verse=verse).first()
    if row:
        name = get_book(slug)[1]
        return {'reference': f'{name} {chapter}:{verse}', 'book': slug, 'chapter': chapter,
                'verse': verse, 'text': row.text, 'date': day.isoformat()}
    # Banco ainda sem a Bíblia importada: usa a lista curta de reserva.
    return {**DAILY_VERSES[index % len(DAILY_VERSES)], 'date': day.isoformat()}

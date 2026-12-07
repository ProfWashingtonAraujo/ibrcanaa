from importlib import import_module

from django.apps import apps
from django.test import TestCase

from .models import Ministry

migration = import_module('core.migrations.0032_ministry_leaders')

PRODUCTION_LIKE = [
    ('Canaã Kids', 'Juliana Bastos', 'Melhores momentos com as crianças.'),
    ('Música', 'Phelipe', 'Melhores músicas.'),
    ('Escola Biblica Dominical', 'Irmã Maria', 'Escola biblica para Educação Cristã.'),
    ('Casais', 'Jorge', 'Encontros de casais.'),
    ('PGs', 'Pastor Carlos e Pastor Marcio.', 'PG de Doutrina e PG de Casais.'),
    ('Jovens', 'Guido', 'Grupo de jovens todos os sábados.'),
]


def seed():
    for name, leader, description in PRODUCTION_LIKE:
        Ministry.objects.create(name=name, leader_name=leader, description=description)


def run():
    migration.apply_leaders(apps, None)


def leader(name):
    return Ministry.objects.get(name=name).leader_name


class MinistryLeadersMigrationTests(TestCase):
    def test_updates_existing_leaders_keeping_roles(self):
        seed()
        run()
        self.assertEqual(leader('Canaã Kids'), 'Juliana e Fabiana')
        self.assertEqual(leader('Música'), 'Philipe, Raquel Carvalho e Victor Hugo')
        self.assertEqual(leader('Casais'), 'Jorge e Emily')
        self.assertEqual(leader('Escola Biblica Dominical'), 'Irmã Maria; secretária: Cláudia')
        self.assertEqual(leader('Jovens'), 'Guido; conselheiros: André e Kris (outros, a confirmar)')

    def test_ministries_outside_the_list_are_untouched(self):
        seed()
        run()
        self.assertEqual(leader('PGs'), 'Pastor Carlos e Pastor Marcio.')
        self.assertEqual(Ministry.objects.get(name='Canaã Kids').description, 'Melhores momentos com as crianças.')

    def test_creates_the_six_new_departments(self):
        seed()
        run()
        self.assertEqual(Ministry.objects.count(), 12)
        self.assertEqual(leader('EBEC'), 'Rúbia')
        self.assertEqual(leader('Departamento de Oração'), 'Maria Helena')
        self.assertEqual(leader('Departamento de Missões'), 'Ademir Júnior e Valneizia')
        self.assertEqual(leader('Sociedade Feminina'), 'A confirmar')
        self.assertEqual(leader('Sociedade Masculina'), 'Antognione (a confirmar)')
        self.assertEqual(leader('Departamento de Eventos'), 'A confirmar')
        for ministry in Ministry.objects.filter(name__in=[n for n, _l, _d in migration.NEW_MINISTRIES]):
            self.assertEqual(ministry.status, Ministry.Status.ACTIVE)
            self.assertTrue(ministry.description)

    def test_does_not_overwrite_a_leader_edited_in_the_meantime(self):
        seed()
        Ministry.objects.filter(name='Casais').update(leader_name='Pedro e Ana')
        run()
        self.assertEqual(leader('Casais'), 'Pedro e Ana')
        self.assertEqual(leader('Música'), 'Philipe, Raquel Carvalho e Victor Hugo')

    def test_running_twice_changes_nothing_more(self):
        seed()
        run()
        Ministry.objects.filter(name='EBEC').update(description='Texto editado no painel.')
        run()
        self.assertEqual(Ministry.objects.count(), 12)
        self.assertEqual(Ministry.objects.get(name='EBEC').description, 'Texto editado no painel.')
        self.assertEqual(leader('Jovens'), 'Guido; conselheiros: André e Kris (outros, a confirmar)')

    def test_does_not_duplicate_a_department_that_already_exists(self):
        seed()
        Ministry.objects.create(name='ebec', leader_name='Outra pessoa')
        run()
        self.assertEqual(Ministry.objects.filter(name__iexact='EBEC').count(), 1)
        self.assertEqual(Ministry.objects.get(name__iexact='EBEC').leader_name, 'Outra pessoa')

    def test_empty_database_is_left_alone(self):
        run()
        self.assertFalse(Ministry.objects.exists())

"""Atualiza os líderes dos ministérios e cria os departamentos que ainda não existiam.

Dados da lista de responsáveis enviada pela liderança (dezembro de 2026). Cuidados:
- só troca um líder se ele ainda for o valor encontrado na consulta que precedeu esta migração;
  se alguém já o editou no painel, o valor atual é mantido;
- só cria um ministério se ainda não existir um com o mesmo nome;
- em um banco sem nenhum ministério (instalação nova, testes) não faz nada;
- roda uma única vez, então não recria um ministério que for apagado depois.
"""
from django.db import migrations

# (nome do ministério, líder atual esperado, novo líder)
LEADER_UPDATES = [
    ('Canaã Kids', 'Juliana Bastos', 'Juliana e Fabiana'),
    ('Música', 'Phelipe', 'Philipe, Raquel Carvalho e Victor Hugo'),
    ('Casais', 'Jorge', 'Jorge e Emily'),
    ('Escola Biblica Dominical', 'Irmã Maria', 'Irmã Maria; secretária: Cláudia'),
    ('Jovens', 'Guido', 'Guido; conselheiros: André e Kris (outros, a confirmar)'),
]

# (nome, líder, descrição pública). As descrições são provisórias e podem ser editadas no painel.
NEW_MINISTRIES = [
    ('EBEC', 'Rúbia', 'Encontros da EBEC às sextas-feiras, às 19h.'),
    ('Departamento de Oração', 'Maria Helena', 'Momentos de oração e intercessão pela igreja.'),
    ('Departamento de Missões', 'Ademir Júnior e Valneizia', 'Apoio e envolvimento da igreja com a obra missionária.'),
    ('Sociedade Feminina', 'A confirmar', 'Comunhão e serviço entre as mulheres da igreja.'),
    ('Sociedade Masculina', 'Antognione (a confirmar)', 'Comunhão e serviço entre os homens da igreja.'),
    ('Departamento de Eventos', 'A confirmar', 'Organização dos eventos e encontros da igreja.'),
]


def apply_leaders(apps, schema_editor):
    Ministry = apps.get_model('core', 'Ministry')
    if not Ministry.objects.exists():
        return
    for name, current_leader, new_leader in LEADER_UPDATES:
        Ministry.objects.filter(name__iexact=name, leader_name=current_leader).update(leader_name=new_leader)
    for name, leader, description in NEW_MINISTRIES:
        if not Ministry.objects.filter(name__iexact=name).exists():
            Ministry.objects.create(name=name, leader_name=leader, description=description, status='active')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0031_reading_plan_settings'),
    ]

    operations = [
        migrations.RunPython(apply_leaders, migrations.RunPython.noop),
    ]

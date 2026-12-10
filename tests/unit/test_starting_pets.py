import json
from types import SimpleNamespace

import pytest
from app.lib.companions import starting_pets, catalog
from app.lib.data import load_backgrounds
from system.cairn.web.char_utils import generate_character
from system.cairn.web.generator import parse_character


@pytest.mark.parametrize(
    'background,table,index,name',
    [
        ('Half Witch', 'table1', 3, 'Raven Familiar'),
        ('Prowler', 'table1', 4, 'Hollow Wolf'),
        ('Half Witch', 'table1', 2, 'Living Nightmare'),
        ('Aurifex', 'table1', 1, 'Dematerialized Pet'),
        ('Aurifex', 'table2', 5, 'Homunculus'),
        ('Kettlewright', 'table2', 5, 'Carrion Cat'),
        ('Kettlewright', 'table1', 5, 'Donkey'),
        ('Bonekeeper', 'table1', 3, 'Donkey'),
        ('Mountebank', 'table2', 5, 'Alchemical Tattoo'),
        *[
            ('Outrider', 'table2', i, name)
            for i, name in enumerate(
                ['Heavy Destrier', 'Blacklegged Dandy', 'Rivertooth', 'Piebald Cob', 'Linden White', 'Stray Fogger']
            )
        ],
    ],
)
def test_every_explicit_pet_reward(app_with_babel, background, table, index, name):
    with app_with_babel.test_request_context('/'):
        option = load_backgrounds()[background][table]['options'][index]
        parent = SimpleNamespace(
            hp=4, hp_max=4, strength=10, strength_max=10, dexterity=11, dexterity_max=11, willpower=12, willpower_max=12
        )
        pets = starting_pets(parent, [option, option])
        assert len(pets) == 1
        pet = pets[0]
        assert pet.name == name
        template = catalog('pet')[name]
        portraits = [template.get('image_url')] + [animal['image_url'] for animal in template.get('roll', [])]
        assert pet.image_url in portraits and pet.image_url and pet.custom_image is False  # Its portrait (#582).
        if name == 'Living Nightmare':
            assert pet.hp == 4 and pet.willpower == 12
        elif name == 'Alchemical Tattoo':  # A dog, a cat or a bird, rolled (#582).
            animal = next(a for a in template['roll'] if a['hp'] == pet.hp)
            assert (pet.strength, pet.attack) == (animal['strength'], animal['attack']) and animal['notes'] in pet.notes
        elif template.get('slots') and template.get('hp') is None:  # A mount without stats rolls them (#537).
            assert 1 <= pet.hp <= 6 and 3 <= pet.strength <= 18 and pet.attack == 'Hooves (d6)'
        else:
            assert pet.hp == template.get('hp')


@pytest.mark.parametrize('animal', ['Dog', 'Cat', 'Bird'])
def test_the_alchemical_tattoo_rolls_its_animal(app_with_babel, monkeypatch, animal):
    import app.lib.companions as companions

    monkeypatch.setattr(companions, 'choice', lambda options: next(o for o in options if o['name'] == animal))
    with app_with_babel.test_request_context('/'):
        template = catalog('pet')['Alchemical Tattoo']
        rolled = next(o for o in template['roll'] if o['name'] == animal)
        (pet,) = starting_pets(SimpleNamespace(), [{'pets': ['Alchemical Tattoo']}])
        assert pet.name == pet.role == 'Alchemical Tattoo' and pet.image_url == rolled['image_url']
        assert (pet.hp, pet.strength, pet.dexterity, pet.willpower, pet.attack) == (
            rolled['hp'],
            rolled['strength'],
            rolled['dexterity'],
            rolled['willpower'],
            rolled['attack'],
        )
        assert pet.notes == template['notes'] + '\n\n' + rolled['notes']


def test_every_catalog_pet_has_a_portrait_and_mounts_have_their_stats(app_with_babel):
    from app.lib.data import load_images

    portraits = load_images(include_categories=True)
    with app_with_babel.test_request_context('/'):
        for name, template in catalog('pet').items():
            for portrait in (
                [animal['image_url'] for animal in template['roll']] if 'roll' in template else [template['image_url']]
            ):
                assert portrait in portraits, name
            if template.get('slots') and name != 'Donkey':  # The Donkey still rolls its stats (#537).
                assert all(template.get(stat) for stat in ('hp', 'strength', 'dexterity', 'willpower')), name


def test_generator_json_and_print_parser_keep_starting_mount(app_with_babel):
    with app_with_babel.test_request_context('/'):
        generated, raw = generate_character('Outrider')
        data = json.loads(raw)
        assert data['pets'][0]['name'] == generated.table2.option['pets'][0]
        character = parse_character(data)
        assert len(character.pets) == 1
        assert json.loads(character.toJSON())['pets'] == data['pets']


def test_no_pet_for_unrelated_options(app_with_babel):
    with app_with_babel.test_request_context('/'):
        assert starting_pets(SimpleNamespace(), [None, {'description': 'Raven Familiar'}]) == []

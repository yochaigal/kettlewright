from __future__ import annotations

from typing import Any
from kettlewright import system
from app.models import Character
from app.lib.data import load_backgrounds, load_traits, load_bonds, load_omens
from app.lib.roll import roll_list, roll_dict
import random
import json
from flask_babel import _, gettext
from app.lib.translations import N_, translate_term

NO_ARMOR = 'No upper body protection, no helmet nor shield'


# Retrieve character data
def get_character(character_id: int | str) -> Character | None:
    character = Character.query.filter_by(id=character_id).first()
    return character


def item_text(item: dict[str, Any]) -> str:
    name = translate_term(item['name'], 'equipment')
    tags = []
    for t in item['tags']:
        if t == 'bonus defense':
            continue
        if t == 'uses':
            tags.append(str(item['uses']) + ' ' + _('uses'))
            continue
        if t == "charges":
            c = item['charges']
            if "max_charges" in item:
                mc = item['max_charges']
            else:
                mc = c
            tags.append(str(c) + '/' + str(mc) + ' ' + _('charges'))
            continue
        if t == '1 Armor' or t == '2 Armor' or t == '3 Armor':
            v = _(t)
            if 'bonus defense' in item['tags']:
                v = '+' + v
            if v not in tags:
                tags.append(v)
            continue
        tags.append(_(t))
    result = name
    if len(tags) > 0:
        result = result + ' (' + ', '.join(tags) + ')'
    return result


class TraitValue:
    def __init__(self, name: str, value: str) -> None:
        self.name = name
        self.value = value


# The whole trait sentence as one message, so each language can order the
# words its own way. Values are passed in lowercase, as they sit mid-sentence.
TRAITS_SENTENCE = N_(
    'You have a %(physique)s physique, %(skin)s skin, and '
    '%(hair)s hair. Your face is %(face)s, your speech '
    '%(speech)s. You have %(clothing)s clothing. You are '
    '%(virtue)s and %(vice)s.'
)
TRAIT_KEYS = ('physique', 'skin', 'hair', 'face', 'speech', 'clothing', 'virtue', 'vice')


# Traits in table order: Physique, Skin, Hair, Face, Speech, Clothing, Virtue, Vice
def traits_sentence(traits: list[TraitValue]) -> str:
    values = [translate_term(t.value, 'character trait: ' + t.name) for t in traits]
    sentence = gettext(TRAITS_SENTENCE)
    if sentence != TRAITS_SENTENCE:
        return sentence % {key: value.lower() for key, value in zip(TRAIT_KEYS, values)}
    # Languages without the full sentence keep the word-by-word form.
    names = [_(t.name) for t in traits]
    return (
        _('You have a')
        + ' '
        + values[0]
        + ' '
        + names[0]
        + ', '
        + values[1]
        + ' '
        + names[1]
        + ', '
        + _('and')
        + ' '
        + values[2]
        + ' '
        + names[2]
        + '. '
        + _('Your')
        + ' '
        + names[3]
        + ' '
        + _('is')
        + ' '
        + values[3]
        + ', '
        + _('your')
        + ' '
        + names[4]
        + ' '
        + values[4]
        + '. '
        + _('You have')
        + ' '
        + values[5]
        + ' '
        + names[5]
        + '. '
        + _('You are')
        + ' '
        + values[6]
        + ' '
        + _('and')
        + ' '
        + values[7]
        + '.'
    )


def traits_text(age: int | str, traits: list[TraitValue]) -> str:
    txt = traits_sentence(traits) + ' '
    if age != "" and int(age) > 0:
        txt += _('You are %(num)s years old.', num=age)
    return txt


def translate_paragraphs(text: str | None) -> str:
    """Translate each blank-line-separated block on its own.

    Fieldwarden and Outrider characters get two bonds joined by a blank line;
    the joined text is not a catalog entry, so it must be translated per bond.
    """
    if not text:
        return ''
    return '\n\n'.join(_(part) if part.strip() else part for part in text.split('\n\n'))


class TableValue:
    def __init__(self, question: str, option: dict[str, Any]) -> None:
        self.question = question
        self.option = option


class AttrsValue:
    def __init__(self) -> None:
        self.str = 10
        self.dex = 10
        self.wil = 10
        self.armor = 0
        self.hp = 1


class GeneratedCharacter:
    def __init__(self) -> None:
        self.name = ""
        self.background: dict[str, Any] | None = None
        self.background_name = ""
        self.bond: dict[str, Any] | None = None
        self.bond2: dict[str, Any] | None = None  # Second bond for Fieldwarden/Outrider
        self.omen: str | None = None
        self.items: list[dict[str, Any]] = []
        self.table1: TableValue | None = None
        self.table2: TableValue | None = None
        self.attributes: AttrsValue | None = None
        self.traits: list[Any] = []
        self.pets: list[dict[str, Any]] = []
        self.gold = 0
        self.age = 10
        self.slots = 0
        self.description = ""
        self.containers: list[dict[str, Any]] = []

    def used_slots(self) -> int:
        # The sheet's rule (kettlewright): a petty item takes no slot, even if also bulky.
        return sum(system().inventory.item_size(item) for item in self.items)

    def armor(self) -> int:
        return system().armor_value([dict(item, location=item.get('location', 0)) for item in self.items])

    def container_items(self) -> str:
        r = []
        for c in self.containers:
            r.append(c['name'] + ' (' + str(c['slots']) + ')')
        return ", ".join(r)

    def toJSON(self) -> dict[str, Any]:
        # Only a generated character is exported: it has its attributes, bond and both background tables.
        assert self.attributes and self.bond and self.table1 and self.table2, 'generate the character first'
        r: dict[str, Any] = {}
        r['armor'] = self.attributes.armor
        if r['armor'] == NO_ARMOR:
            r['armor'] = 0
        r['background'] = _(self.background_name)
        r['bonds'] = _(self.bond['description'])
        if self.bond2:
            r['bonds'] += '\n\n' + _(self.bond2['description'])
        r['containers'] = self.containers
        r['deprived'] = False
        r['description'] = _(self.description)
        r['dexterity'] = self.attributes.dex
        r['dexterity_max'] = self.attributes.dex
        r['gold'] = self.gold
        r['hp'] = self.attributes.hp
        r['hp_max'] = self.attributes.hp
        tritems = []
        for it in self.items:
            tit = it
            tit['name'] = _(tit['name'])
            if 'description' in tit:
                tit['description'] = _(tit['description'])
            tritems.append(tit)
        r['items'] = tritems
        r['name'] = self.name
        r['notes'] = ''
        for index, table in enumerate((self.table1, self.table2), 1):
            r[f'background_table{index}_question'] = _(table.question)
            r[f'background_table{index}_answer'] = _(table.option['description'])
        r['omens'] = _(self.omen)
        r['scars'] = ''
        r['strength'] = self.attributes.str
        r['strength_max'] = self.attributes.str
        r['traits'] = traits_text(self.age, self.traits)
        r['willpower'] = self.attributes.wil
        r['willpower_max'] = self.attributes.wil
        r['image_url'] = "default-portrait.webp"
        from types import SimpleNamespace
        from app.lib.companions import starting_pets

        r['pets'] = [
            pet.export() for pet in starting_pets(SimpleNamespace(**r), [self.table1.option, self.table2.option])
        ]
        return r


def find_background(list: dict[str, dict[str, Any]], bkg: str) -> str:
    keys = {}
    for k in list:
        keys[k.casefold()] = k
    return keys[bkg.casefold()]


def generate_character(bkg: str | None) -> tuple[GeneratedCharacter, str]:
    genchar = GeneratedCharacter()

    bkgs = load_backgrounds()
    keys = []
    for k in bkgs:
        keys.append(k)
    selected = keys[random.randint(0, len(keys) - 1)]
    if bkg and bkg != "":
        bc = find_background(bkgs, bkg)
        if bc:
            selected = bc
    genchar.background = bkgs[selected]
    genchar.description = genchar.background['background_description']
    genchar.background_name = selected

    name = genchar.background['names'][random.randint(0, len(genchar.background['names']) - 1)]
    genchar.name = str(_(name))

    omens = load_omens()
    genchar.omen = omens[random.randint(0, len(omens) - 1)]

    items = genchar.background['starting_gear']
    t1q = genchar.background['table1']['question']
    t1o = genchar.background['table1']['options'][random.randint(0, len(genchar.background['table1']['options']) - 1)]
    if "items" in t1o:
        for it in t1o['items']:
            items.append(it)
    genchar.table1 = TableValue(t1q, t1o)

    t2q = genchar.background['table2']['question']
    t2o = genchar.background['table2']['options'][random.randint(0, len(genchar.background['table2']['options']) - 1)]
    if "items" in t2o:
        for it in t2o['items']:
            items.append(it)
    genchar.table2 = TableValue(t2q, t2o)

    bonds = load_bonds()
    genchar.bond = bonds[random.randint(0, len(bonds) - 1)]

    bonds_required = get_required_bonds_count(selected, t1o.get('description', ''))
    genchar.bond2 = None

    if bonds_required == 2:
        genchar.bond2 = roll_bond_excluding([genchar.bond['description']])

    if 'items' in genchar.bond:
        for it in genchar.bond['items']:
            if 'tags' not in it:
                it['tags'] = []
            items.append(it)

    if genchar.bond2 and 'items' in genchar.bond2:
        for it in genchar.bond2['items']:
            if 'tags' not in it:
                it['tags'] = []
            items.append(it)

    filtered = []
    check = {}
    for it in items:
        if it['name'] not in check:
            check[it['name']] = True
            it['title'] = item_text(it)
            filtered.append(it)
    genchar.items = filtered

    genchar.attributes = AttrsValue()

    # The system's creation dice (kettlewright): 3d6 for each attribute and 1d6 for HP in Cairn. This generator
    # rolled a flat 3-18 before, unlike character creation.
    for stat in system().sheet_stats:
        setattr(genchar.attributes, stat.abbr.lower(), system().roll_stat(stat.key, random))
    genchar.attributes.armor = genchar.armor()

    traits = load_traits()
    for key in traits:
        val = traits[key][random.randint(0, len(traits[key]) - 1)]
        genchar.traits.append(TraitValue(key, val))

    genchar.age = random.randint(2, 40) + 10
    genchar.gold = random.randint(3, 18)
    if 'gold' in genchar.bond and genchar.bond['gold'] != '':
        genchar.gold += int(genchar.bond['gold'])
    if genchar.bond2 and 'gold' in genchar.bond2 and genchar.bond2['gold'] != '':
        genchar.gold += int(genchar.bond2['gold'])

    genchar.slots = genchar.used_slots()

    # apply ids and location to items
    idx = 1
    for it in genchar.items:
        it['id'] = idx
        it['location'] = 0
        idx += 1

    genchar.containers.extend(system().inventory.default_containers())
    from app.lib.inventory import starting_containers

    specs = list(genchar.background.get('starting_containers', []))
    specs += t1o.get('containers', []) + t2o.get('containers', [])
    genchar.containers.extend(starting_containers(specs, genchar.items))

    generated_data = genchar.toJSON()
    genchar.pets = generated_data['pets']
    json_data = json.dumps(generated_data)

    return genchar, json_data


# used for character creation inventory
class DummyCharacter:
    def __init__(self) -> None:
        self.name = ""
        self.background = None
        self.background_name = ""
        self.bond = None
        self.omen = None
        self.items = '[]'
        self.table1 = None
        self.table2 = None
        self.attributes = None
        self.traits = ''
        self.gold = 0
        self.age = 10
        self.slots = 0
        self.description = ""
        self.containers = json.dumps(system().inventory.default_containers())


def find_background_table_option(
    background: dict[str, Any] | None, tablename: str, option: str | None
) -> dict[str, Any] | None:
    if background and tablename in background and 'options' in background[tablename]:
        for it in background[tablename]['options']:
            if 'description' not in it:
                continue
            if it['description'] == option:
                return it
    return None


def find_bond_by_description(desc: str | None) -> dict[str, Any] | None:
    bonds = load_bonds()
    for b in bonds:
        if b['description'] == desc:
            return b
    return None


def roll_bond_excluding(excluded_descriptions: list[str] | None = None) -> dict[str, Any]:
    """Roll a random bond, excluding any bonds with descriptions in the excluded list."""
    if excluded_descriptions is None:
        excluded_descriptions = []

    bonds = load_bonds()
    available_bonds = [b for b in bonds if b['description'] not in excluded_descriptions]

    if not available_bonds:
        available_bonds = bonds

    return roll_list(available_bonds)


def random_background() -> tuple[str, dict[str, Any]]:
    bkgs = load_backgrounds()
    key, background = roll_dict(bkgs)
    return key, background


def random_name(background: dict[str, Any] | None) -> str:
    if background != None and 'names' in background:
        return str(_(roll_list(background['names'])))
    names = []
    bkgs = load_backgrounds()
    for key in bkgs:
        names.extend(bkgs[key]['names'])
    return str(_(roll_list(names)))


def random_table_option(background: dict[str, Any] | None, name: str) -> dict[str, Any] | None:
    if not background or name not in background:
        return None
    return roll_list(background[name]['options'])


# ["Physique", "Skin", "Hair", "Face", "Speech", "Clothing", "Virtue", "Vice"]
def random_trait(name: str) -> str | None:
    traits = load_traits()
    if name not in traits:
        return None
    return roll_list(traits[name])


def random_bond() -> dict[str, Any]:
    b = roll_list(load_bonds())
    return b


def random_omen() -> str:
    b = roll_list(load_omens())
    return b


def get_required_bonds_count(background_name: str, table1_option_desc: str | None = None) -> int:
    """
    Determine how many bonds a background should have based on rules.

    Args:
        background_name: Name of the background (e.g., "Fieldwarden")
        table1_option_desc: Description of table1 option selected (for Outrider)

    Returns:
        int: Number of bonds this background should have (1 or 2)
    """
    backgrounds = load_backgrounds()

    if background_name not in backgrounds:
        return 1  # Default case

    background = backgrounds[background_name]

    # Check if background description mentions second bond
    if "Roll a second time on the Bonds table" in background.get('background_description', ''):
        return 2

    # Check table1 options for Outrider and similar backgrounds
    if table1_option_desc and "roll a second time on the Bonds table" in table1_option_desc:
        return 2

    return 1

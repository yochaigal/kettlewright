from __future__ import annotations

from typing import Any
import json
import re
import uuid
from app.lib.data import safeint
from app.models import db, Party, Character, Companion
from kettlewright import system
from flask_babel import _
from app.lib.translations import translate_term
from flask import abort

FATIGUE_NAME = system().fatigue  # The item that marks Fatigue (kettlewright): 'Fatigue' in Cairn.
CARRYING_NAME = "Carrying"
COINS_ID = "coins"
non_editable_items = [FATIGUE_NAME]


def bring_fatigue_to_end(item: dict[str, Any]) -> str:
    if item["name"] == FATIGUE_NAME:
        return "zzzzzzzzzzzzz"
    if item["name"].startswith(CARRYING_NAME):
        return "zzzzzzzzzz"
    else:
        return item["name"]


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _json_list(text: str | None) -> list[dict[str, Any]]:
    try:
        data = json.loads(text or '[]')
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def tidy_item(item: dict[str, Any]) -> dict[str, Any]:
    """Fill in what a stored item may lack (#600): its name, its tags as a list, its location as a number, and the
    counts its 'uses' or 'charges' tag needs (0 when missing)."""
    if not isinstance(item.get('name'), str):
        item['name'] = '' if item.get('name') is None else str(item['name'])
    if not isinstance(item.get('tags'), list):
        item['tags'] = []
    item['location'] = _int_or_none(item.get('location')) or 0
    if 'uses' in item['tags']:
        item['uses'] = _int_or_none(item.get('uses')) or 0
    if 'charges' in item['tags']:
        item['charges'] = _int_or_none(item.get('charges')) or 0
        item['max_charges'] = max(item['charges'], _int_or_none(item.get('max_charges')) or 0)
    return item


def carrying_items(carrier_id: int | str, container_id: int | str, name: str, load: int) -> list[dict[str, Any]]:
    """Reservation items that make a carried container take `load` slots in its carrier.

    Every two slots are one bulky item, so a cart (load 2) shows as a single tile.
    """
    load = int(load)
    base = uuid.uuid4().hex
    sizes = [2] * (load // 2) + [1] * (load % 2)
    return [
        {
            "id": base + "_" + str(i),
            "name": "Carrying " + name,
            "editable": False,
            "location": int(carrier_id),
            "tags": ["bulky"] if size == 2 else [],
            "carrying": int(container_id),
        }
        for i, size in enumerate(sizes)
    ]


def starting_containers(
    specs: list[dict[str, Any]], items: list[dict[str, Any]], next_id: int = 1
) -> list[dict[str, Any]]:
    """Build containers from background data and append their load reservations to items.

    `carried_by` names the carrying container ("main" or another starting container
    such as "Donkey"); `load` is how many of its slots the container takes.
    """
    ids = {'main': 0}
    built = []
    for spec in specs:
        container: dict[str, Any] = {
            'id': next_id,
            'name': spec.get('name') or '?',
            'slots': safeint(spec.get('slots')),
        }
        ids.setdefault(container['name'].lower(), next_id)
        built.append((container, spec))
        next_id += 1
    for container, spec in built:
        load = safeint(spec.get('load'))
        carrier = str(spec.get('carried_by', '')).strip()
        carrier_id = int(carrier) if carrier.isdigit() else ids.get(carrier.lower())
        if load > 0 and carrier_id is not None and carrier_id != container['id']:
            container['carried_by'] = str(carrier_id)
            container['load'] = load
            items.extend(carrying_items(carrier_id, container['id'], container['name'], load))
    return [container for container, _spec in built]


class Inventory:
    # character can be a player character or a party
    # character: a party, a character or a companion, or the creation page's stand-in for a new character.
    def __init__(self, character: Party | Character | Companion | Any) -> None:
        self.character = character

        self.parse(character)
        self.select(0)
        self.itemsWithRolls = True

    def setItemsWithRolls(self, value: bool) -> None:
        self.itemsWithRolls = value

    def parse(self, character: Party | Character | Companion | Any) -> None:
        # Stored inventories can be older or odder than the editor makes them today (#600): a container without
        # an id or with blank slots, an item tagged 'charges' with no count. They are tidied here, as they are
        # read, so the sheet still opens.
        containers = [
            c for c in _json_list(character.containers) if isinstance(c, dict) and _int_or_none(c.get('id')) is not None
        ]
        if isinstance(character, Character) and not any(_int_or_none(c.get('id')) == 0 for c in containers):
            containers.insert(0, system().inventory.default_containers()[0])  # A character always has its main one.
        cdict = {}
        # A capacity from a stat (kettlewright: Strength + 8) sizes the main inventory on every load.
        capacity = (
            character.mainCapacity()
            if system().inventory.capacity_from and hasattr(character, 'mainCapacity')
            else None
        )
        for c in containers:
            c['id'] = _int_or_none(c['id'])
            slots = _int_or_none(c.get('slots'))
            c['slots'] = slots if slots is not None else (system().inventory.main_slots if c['id'] == 0 else 0)
            if c.get('on_the_ground'):
                c['name'] = 'on the ground'
            if not isinstance(c.get('items'), list):
                c["items"] = []
            if capacity is not None and c.get('id') == 0:
                c['slots'] = capacity
            cdict[c["id"]] = c
        for i in _json_list(character.items):
            if not isinstance(i, dict) or _int_or_none(i.get('location')) not in cdict:
                continue
            tidy_item(i)
            c = cdict[i["location"]]
            i["is_empty"] = False
            c["items"].append(i)
        containers.sort(key=lambda x: x["id"])
        for c in containers:
            if "items" in c:
                c["items"].sort(key=bring_fatigue_to_end)
        self.containers = containers
        self.add_coins(cdict.get(0))

    def add_coins(self, main: dict[str, Any] | None) -> None:
        """Coins worth 100gp or more take one slot in the main inventory (#507).

        The slot is not a stored item: it comes and goes with the gold, so nothing can
        edit, move, drop or delete it, and every slot count that reads the containers sees it.
        """
        gold = getattr(self.character, 'gold', 0) if isinstance(self.character, (Character, Companion)) else 0
        rules = system().inventory
        slots = rules.coin_slots(gold)  # One from 100gp (Cairn), or one per 100 after the first 100.
        if main is None or not slots:
            return
        description = (
            _("A bag of coins worth 100gp or more is not petty: it takes one slot until you carry less than 100gp.")
            if not rules.coins_per_slot
            else _(
                "The first %(free)s coins are free to carry; then every %(per)s take a slot.",
                free=rules.coins_free,
                per=rules.coins_per_slot,
            )
        )
        main["items"].append(
            {
                "id": COINS_ID,
                "name": _("Coins"),
                "tags": [f"{int(gold)} {_('gp')}"],
                "location": 0,
                "coins": int(gold),
                "coin_slots": slots,
                "is_empty": False,
                "editable": False,
                "removable": False,
                "description": description,
            }
        )

    def slot_layout(self) -> dict[str, Any]:
        from app.lib.inventory_slots import arrange_slots

        return arrange_slots(self.selected_container['items'], self.selected_container['slots'])

    def pin_slots(self, container_id: str | int) -> None:
        """Keep legacy items in their displayed slots before changing the list."""
        if not isinstance(self.character, (Character, Companion)):
            return
        from app.lib.inventory_slots import arrange_slots

        container = self.get_container(container_id)
        if container is None:
            return
        positions = arrange_slots(container['items'], container['slots'])['positions']
        items = json.loads(self.character.items or '[]')
        for item in items:
            if item['location'] == int(container_id) and str(item['id']) in positions:
                item['slot'] = positions[str(item['id'])]
        self.character.items = json.dumps(items)

    def place_item(self, item_id: str, slot: int, commit: bool = True) -> None:
        from app.lib.inventory_slots import arrange_slots, item_size

        item = self.get_item(item_id)
        if item is None:
            abort(404)
        container = self.container(item['location'])
        size = item_size(item)
        if not size or not 0 <= slot <= int(container['slots']) - size:
            abort(400, description='The item does not fit in these slots.')
        if size == 2:
            slot -= slot % 2
        current = arrange_slots(container['items'], container['slots'])
        items = json.loads(self.character.items or '[]')
        for entry in items:
            if entry['location'] == item['location'] and item_size(entry):
                entry['slot'] = current['positions'][str(entry['id'])]
                if str(entry['id']) == str(item_id):
                    entry['slot'] = slot
        arranged = arrange_slots(
            [entry for entry in items if entry['location'] == item['location']], container['slots'], first_id=item_id
        )
        if current['used'] <= int(container['slots']) and any(row['overflow'] for row in arranged['rows']):
            abort(400, description='The item does not fit in these slots.')
        for entry in items:
            if entry['location'] == item['location'] and item_size(entry):
                entry['slot'] = arranged['positions'][str(entry['id'])]
        self.character.items = json.dumps(items)
        if commit:
            db.session.commit()
        self.parse(self.character)
        self.select(item['location'])

    def free_slots(self, container_id: int) -> int:
        from app.lib.inventory_slots import item_size

        container = self.container(container_id)
        used = sum(item_size(item) for item in container['items'] if not item.get('is_empty'))
        return max(0, int(container['slots']) - used)

    def move_to_container(self, item_id: str, container_id: str, commit: bool = True) -> dict[str, Any]:
        """Move an item into another container, into its first free slot.

        Fatigue and the slots a carried container takes up stay where they
        are, and nothing moves to or from the ground this way. The other
        items in both containers keep their slots.
        """
        from app.lib.inventory_slots import item_size

        item = self.get_item(item_id)
        target = self.get_container(container_id) if str(container_id).lstrip('-').isdigit() else None
        if item is None or target is None:
            abort(404)
        source_id, target_id = int(item['location']), int(target['id'])
        if source_id == target_id:
            return item
        if item['name'] in non_editable_items or 'carrying' in item:
            abort(400, description='This item cannot change containers.')
        self.require_regular_container(source_id)
        self.require_regular_container(target_id)
        if item_size(item) > self.free_slots(target_id):
            abort(400, description='There is not enough room in that container.')
        self.pin_slots(source_id)
        self.pin_slots(target_id)
        from app.lib.inventory_slots import arrange_slots

        items = json.loads(self.character.items or '[]')
        for entry in items:
            if str(entry['id']) == str(item_id):
                entry['location'] = target_id
                entry.pop('slot', None)
                item = entry
        if item_size(item):  # Save the first free slot there, so it stays put.
            arranged = arrange_slots([entry for entry in items if entry['location'] == target_id], target['slots'])
            item['slot'] = arranged['positions'][str(item['id'])]
        self.character.items = json.dumps(items)
        if commit:
            db.session.commit()
        self.parse(self.character)
        self.select(source_id)
        return item

    # count slots for a container
    def container_slots(self, container: dict[str, Any]) -> int:
        """Slots used in a container: each item's size by the game system (kettlewright: Cairn's bulky 2 and petty 0;
        coins as the system counts them)."""
        rules = system().inventory
        return sum(rules.item_size(it) for it in container["items"] if "tags" in it)

    # decorate items and containers for display
    def decorate(self) -> None:
        for c in self.containers:
            curr_slots = self.container_slots(c)
            if c.get('on_the_ground'):
                c['title'] = 'on the ground'
                c['encumbered'] = False
                for item in c['items']:
                    self.decorate_item(item)
                continue
            c["title"] = c["name"] + " (" + str(curr_slots) + "/" + str(c["slots"]) + ")"
            if c.get("set_down"):
                c["title"] += " · " + _("set down")
            c["used_slots"] = curr_slots
            c["over_capacity"] = curr_slots > int(c["slots"])
            if curr_slots >= int(c["slots"]):
                c["encumbered"] = True
            else:
                c["encumbered"] = False
            for it in c["items"]:
                self.decorate_item(it)
            while len(c["items"]) < int(c["slots"]):  # fill empty slots
                c["items"].append({"name": "", "is_empty": True, "editable": False})

    # decorate single item
    def decorate_item(self, item: dict[str, Any]) -> dict[str, Any]:
        title = translate_term(item["name"], 'equipment')
        item["blocker"] = False
        item["editable"] = True
        item["removable"] = True

        if item["name"] in non_editable_items or "carrying" in item:
            item["editable"] = False

        if "description" in item and item["description"] == "-":
            item["description"] = ""

        if "carrying" in item:
            item["removable"] = False

        if "carrying" in item or item["name"] == FATIGUE_NAME:
            item["blocker"] = True

        if "coins" in item:
            item["editable"] = False
            item["removable"] = False
            item["blocker"] = True

        item["dice"] = []
        # tags
        if "tags" in item and len(item["tags"]) > 0:
            title += " ("
            tt = []
            bf = False
            if "bonus defense" in item["tags"]:
                bf = True
            for tag in item["tags"]:
                # extract dice info
                dice_match = re.findall(r'^d(\d+)(?:\s*\+\s*d(\d+))?$', tag)
                if self.itemsWithRolls:
                    for x in dice_match:
                        for y in x:
                            if y != "":
                                item["dice"].append(int(y))
                # annotate tags
                if tag == "bulky" or tag == "petty":
                    tt.append("<i>" + _(tag) + "</i>")
                elif tag == "uses" and "uses" in item:
                    if item["uses"] == 1:
                        tt.append(_("1 use"))
                    else:
                        tt.append(str(item["uses"]) + " " + _("uses"))
                elif tag == "charges" and "charges" in item and "max_charges" in item:
                    tt.append(str(item["charges"]) + "/" + str(item["max_charges"]) + " " + _("charges"))
                elif "1 Armor" in tag or "2 Armor" in tag or "3 Armor" in tag:
                    if bf:
                        tt.append("+" + _(tag))
                    else:
                        tt.append(_(tag))
                else:
                    if tag != "bonus defense":
                        tt.append(_(tag))
            title += ", ".join(tt)
            title += ") "
        if any(tag in ("1 Armor", "2 Armor", "3 Armor") for tag in item.get("tags", [])):
            if not item.get("armor_active", item.get("name") != "Sloth-Tarp"):
                title += " — " + _("Armor inactive")
        item["title"] = title
        return item

    # select active container
    def select(self, id: int) -> None:
        for c in self.containers:
            if int(id) == c["id"]:
                c["is_selected"] = True
                self.selected_container = c
            else:
                c["is_selected"] = False

    # delete item
    def delete_item(self, container_id: str | int, item_id: str | int, commit: bool = True) -> None:
        self.require_regular_container(container_id)
        idx = 0
        items = json.loads(self.character.items or '[]')
        deleted = None
        for it in items:
            if str(it["id"]) == str(item_id) and it["location"] == int(container_id):
                deleted = items.pop(idx)
                break
            idx += 1
        self.character.items = json.dumps(items)
        if deleted != None and "carrying" in deleted and "location" in deleted:
            containers = self.remove_carried_by(deleted["location"])
            self.character.containers = json.dumps(containers)
        if commit:
            db.session.commit()
        self.parse(self.character)

    # get container
    def get_container(self, container_id: int | str) -> dict[str, Any] | None:
        conts = self.containers
        cnt = None
        for c in conts:
            if c["id"] == int(container_id):
                cnt = c
                break
        return cnt

    def container(self, container_id: int | str) -> dict[str, Any]:
        """The container with this id; 404 when there is none."""
        found = self.get_container(container_id)
        if found is None:
            abort(404)
        return found

    def require_regular_container(self, container_id: int | str) -> None:
        container = self.get_container(container_id)
        if container and container.get('on_the_ground'):
            abort(400, description='Use Drop item or Pick up for items on the ground.')

    def get_containers_wo_items(self) -> list[dict[str, Any]]:
        conts = self.containers
        result = []
        for c in conts:
            result.append({"id": c['id'], "name": c['name'], "slots": c['slots']})
        return result

    # get items for container:
    def get_items_for_container(self, container_id: int, decorated: bool) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        cnt = self.get_container(container_id)
        if cnt == None:
            return result
        items = json.loads(self.character.items or '[]')
        for it in items:
            if it["location"] == int(container_id):
                if decorated:
                    result.append(self.decorate_item(it))
                else:
                    result.append(it)
        return result

    # generate new item id
    def generate_item_id(self) -> str:
        return uuid.uuid4().hex
        # items = json.loads(self.character.items or '[]')
        # max = 0
        # for it in items:
        #     if max <= it["id"]:
        #         max = it["id"]
        # max += 1
        # return max

    # generate new container id
    def generate_container_id(self) -> int:
        cnts = json.loads(self.character.containers or '[]')
        max = 0
        for it in cnts:
            if max <= it["id"]:
                max = it["id"]
        max += 1
        return max

    # add fatigue
    def add_fatigue(self, container_id: int | str) -> None:
        if not system().fatigue:  # A game system without Fatigue (kettlewright).
            return
        cnt = self.get_container(container_id)
        if cnt == None:
            return
        if self.container_slots(cnt) >= cnt["slots"]:
            return
        items = json.loads(self.character.items or '[]')
        new_id = self.generate_item_id()
        items.append(
            {"id": new_id, "name": system().fatigue, "editable": False, "location": int(container_id), "tags": []}
        )
        self.character.items = json.dumps(items)
        db.session.commit()
        self.parse(self.character)

    # get containers other than selected
    def get_other_containers(self, container_id: str | int) -> list[dict[str, Any]]:
        result = []
        for c in self.containers:
            if c["id"] != int(container_id):
                result.append(c)
        return result

    # remove carrying tag from items
    def remove_carrying(self, container_id: str | int) -> list[dict[str, Any]]:
        result = []
        items = json.loads(self.character.items or '[]')
        for it in items:
            if "carrying" not in it or int(it["carrying"]) != int(container_id):
                result.append(it)
        return result

    # add carrying tag
    def add_carrying(self, carried_by: str, container_id: int | str, name: str, amount: int) -> list[dict[str, Any]]:
        items = json.loads(self.character.items or '[]')
        items.extend(carrying_items(carried_by, container_id, name, amount))
        return items

    # remove carried by
    def remove_carried_by(self, carried_by: str | int) -> list[dict[str, Any]]:
        containers = json.loads(self.character.containers or '[]')
        for c in containers:
            if "carried_by" in c and int(c["carried_by"]) == int(carried_by):
                del c["carried_by"]
                if "load" in c:
                    del c["load"]
        return containers

    # update container data
    def update_container(
        self, container_id: str | int, name: str, slots: int | str, carried_by: str | None, load: str | int | None
    ) -> None:
        self.require_regular_container(container_id)
        cnt = self.container(container_id)
        cnt["name"] = name
        cnt["slots"] = int(slots)
        cnt['items'] = []  # clean items, because they will be parsed later

        has_carried = carried_by != None and carried_by != "" and load != "" and load != None and int(load) != 0
        if has_carried:
            cnt["carried_by"] = carried_by
            cnt["load"] = load
        else:
            cnt.pop("carried_by", None)
            cnt.pop("load", None)
            cnt.pop("set_down", None)

        containers = json.loads(self.character.containers or '[]')
        result = []
        for c in containers:
            if c["id"] != int(container_id):
                result.append(c)
        result.append(cnt)

        # Replace all old reservations, including duplicates from earlier edits.
        self.character.items = json.dumps(self.remove_carrying(container_id))
        if has_carried and carried_by and load and not cnt.get("set_down"):
            items = self.add_carrying(carried_by, container_id, name, int(load))
            self.character.items = json.dumps(items)

        self.character.containers = json.dumps(result)
        if cnt.get('mount') and isinstance(self.character, Character):  # A mount's name follows its container's (#537).
            from app.lib.mounts import renamed_container

            renamed_container(self.character, cnt)
        db.session.commit()
        self.parse(self.character)

    # Delete everything a container holds. Load markers of containers it carries stay.
    def clear_container(self, container_id: int) -> None:
        self.require_regular_container(container_id)
        items = json.loads(self.character.items or '[]')
        kept = [it for it in items if int(it["location"]) != int(container_id) or "carrying" in it]
        self.character.items = json.dumps(kept)
        db.session.commit()
        self.parse(self.character)

    # Set a carried container (e.g. a cart) down or pick it back up.
    # While it is set down it keeps its contents but takes no slots in its carrier.
    def set_container_down(self, container_id: int, down: bool) -> None:
        self.require_regular_container(container_id)
        containers = json.loads(self.character.containers or '[]')
        target = next((c for c in containers if c["id"] == int(container_id)), None)
        if target is None:
            abort(404)
        if target.get("carried_by") in (None, "") or not safeint(target.get("load")):
            abort(400, description='Only a container that something carries can be set down.')
        items = self.remove_carrying(container_id)
        if down:
            target["set_down"] = True
        else:
            target.pop("set_down", None)
            items += carrying_items(target["carried_by"], container_id, target["name"], safeint(target["load"]))
        self.character.items = json.dumps(items)
        self.character.containers = json.dumps(containers)
        db.session.commit()
        self.parse(self.character)

    # move items to other container
    def move_items(self, from_container: int | str, to_container: int | str) -> None:
        self.require_regular_container(from_container)
        self.require_regular_container(to_container)
        items = json.loads(self.character.items or '[]')
        for it in items:
            if int(it["location"]) == int(from_container):
                it["location"] = int(to_container)
        self.character.items = json.dumps(items)
        db.session.commit()
        self.parse(self.character)

    # remove items from container
    def remove_items(self, container_id: int | str) -> None:
        self.require_regular_container(container_id)
        items = json.loads(self.character.items or '[]')
        result = []
        for it in items:
            if it["location"] != int(container_id):
                result.append(it)
        self.character.items = json.dumps(result)
        db.session.commit()
        self.parse(self.character)

    # delete container
    def delete_container(self, container_id: str | int, move_to: str | int) -> None:
        self.require_regular_container(container_id)
        if move_to is not None and move_to != '':
            self.require_regular_container(move_to)
        result = []
        containers = json.loads(self.character.containers or '[]')
        for c in containers:
            if c["id"] != int(container_id):
                result.append(c)
            elif c.get('mount') and isinstance(self.character, Character):  # The mount is a plain pet again (#537).
                from app.lib.mounts import container_removed

                container_removed(self.character, c)
        self.character.containers = json.dumps(result)
        items = json.loads(self.character.items or '[]')
        result = []
        for it in items:
            if "carrying" in it and it["carrying"] == int(container_id):
                continue
            result.append(it)
        self.character.items = json.dumps(result)
        db.session.commit()
        self.parse(self.character)
        if move_to != None and move_to != "":
            self.move_items(container_id, move_to)
        else:
            self.remove_items(container_id)

    # add container
    def add_container(self, name: str, slots: int | str, carried_by: str | None, load: str | int | None) -> int:
        new_id = self.generate_container_id()
        containers = json.loads(self.character.containers or '[]')
        obj = {"name": name, "slots": int(slots), "id": new_id}
        if carried_by and load not in ("", None) and int(load or 0) != 0:
            obj["carried_by"] = carried_by
            obj["load"] = load
            items = self.add_carrying(carried_by, new_id, name, int(load))
            self.character.items = json.dumps(items)
        containers.append(obj)
        self.character.containers = json.dumps(containers)
        db.session.commit()
        self.parse(self.character)
        return new_id

    # get item by id
    def get_item(self, item_id: str) -> dict[str, Any] | None:
        items = json.loads(self.character.items or '[]')
        for it in items:
            if isinstance(it, dict) and str(it.get("id")) == str(item_id):
                return tidy_item(it)
        return None

    # create item
    def create_item(
        self,
        name: str,
        tags: str,
        uses: str | int | None,
        charges: str | int | None,
        max_charges: str | int | None,
        container: str | int,
        description: str,
        armor_active: bool | None = None,
        commit: bool = True,
        source: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        cnt = self.get_container(container)
        if cnt == None:
            return None
        if cnt.get('on_the_ground'):
            abort(400, description='Drop items from your character and specify a place.')
        from app.lib.inventory_slots import item_size

        size = item_size({'tags': tags.split(',') if tags else []})
        if size and self.container_slots(cnt) + size > int(cnt['slots']):
            return None
        self.pin_slots(container)
        new_id = self.generate_item_id()
        items = json.loads(self.character.items or '[]')
        # A library item starts from its English source, so unchanged translated text keeps it.
        source = source or {}
        items.append(
            {
                "id": new_id,
                "name": source.get("name", ""),
                "tags": [],
                "location": 0,
                "description": source.get("description", ""),
            }
        )
        self.character.items = json.dumps(items)
        return self.update_item(
            new_id,
            name,
            tags,
            uses,
            charges,
            max_charges,
            container,
            description,
            armor_active=armor_active,
            commit=commit,
        )

    # update item
    def update_item(
        self,
        item_id: str,
        name: str,
        tags: str,
        uses: str | int | None,
        charges: str | int | None,
        max_charges: str | int | None,
        container: str | int,
        description: str,
        armor_active: bool | None = None,
        commit: bool = True,
        ground_action: bool = False,
    ) -> dict[str, Any] | None:
        item = self.get_item(item_id)
        if item is None:
            return None
        if not ground_action:
            self.require_regular_container(item['location'])
            self.require_regular_container(container)
        self.pin_slots(item['location'])
        if item['location'] != int(container):
            self.pin_slots(container)
        item = self.get_item(item_id) or item  # Pinned slots changed it on the record.
        # The editor shows translated text; keep the English source when it comes back unchanged.
        if name != item["name"] and name == translate_term(item["name"], 'equipment'):
            name = item["name"]
        description = description.replace('\r\n', '\n')
        stored = item.get("description") or ""
        if description != stored and stored and description == translate_term(stored):
            description = stored
        item["name"] = name
        if tags != "":
            item["tags"] = tags.split(",")
        else:
            item["tags"] = []
        if not any(tag in item["tags"] for tag in ("1 Armor", "2 Armor", "3 Armor")):
            item["armor_active"] = False
        elif armor_active is not None:
            item["armor_active"] = armor_active
        if "uses" in item["tags"]:
            item['max_uses'] = max(item.get('max_uses', item.get('uses', 0)), safeint(uses))
            item["uses"] = safeint(uses)
        else:
            if "uses" in item:
                del item["uses"]
            item.pop('max_uses', None)
        if "charges" in item["tags"]:
            item["charges"] = safeint(charges)
            item["max_charges"] = safeint(max_charges)
        else:
            if "charges" in item:
                del item["charges"]
            if "max_charges" in item:
                del item["max_charges"]
        item["location"] = int(container)
        item["description"] = description
        items = json.loads(self.character.items or '[]')
        result = []
        for it in items:
            if str(it["id"]) != str(item_id):
                result.append(it)
        result.append(item)
        self.character.items = json.dumps(result)
        if commit:
            db.session.commit()
        self.parse(self.character)
        return item

    # change item amount
    def change_amount(
        self, item_id: str, action: str, prop: str, commit: bool = True, ground_action: bool = False
    ) -> dict[str, Any] | None:
        item = self.get_item(item_id)
        if item is None:
            return None
        if not ground_action:
            self.require_regular_container(item['location'])
        if prop not in item:
            print("cannot find", prop, "in item", item["name"])
            return None
        val = item[prop]
        if action == "plus":
            val += 1
        elif action == "minus":
            val -= 1
        if val < 0:
            val = 0
        if prop == "charges" and val > item["max_charges"]:
            val = item["max_charges"]
        if prop == 'uses':
            item['max_uses'] = max(item.get('max_uses', item[prop]), item[prop], val)
        item[prop] = val
        items = json.loads(self.character.items or '[]')
        result = []
        for it in items:
            if str(it["id"]) != str(item_id):
                result.append(it)
        result.append(item)
        self.character.items = json.dumps(result)
        if commit:
            db.session.commit()
        self.parse(self.character)
        return item

    def transfer_item(
        self,
        item_id: str,
        recipient: Companion | Character | Party,
        container_id: int = 0,
        commit: bool = True,
        ground_action: bool = False,
    ) -> dict[str, Any]:
        """Validate both inventories before moving an item in one transaction."""
        item = self.get_item(item_id)
        if item is None:
            abort(404)
        if "carrying" in item:
            abort(400, description="Carrying markers cannot be transferred.")
        target = Inventory(recipient)
        container = target.get_container(container_id)
        if container is None:
            abort(400, description="Destination container does not exist.")
        source_container = self.get_container(item['location'])
        if not ground_action and (
            container.get('on_the_ground') or (source_container and source_container.get('on_the_ground'))
        ):
            abort(400, description='Use Drop item or Pick up for items on the ground.')
        tags = item.get("tags") or []
        slots = 0 if "petty" in tags else 2 if "bulky" in tags else 1
        if target.container_slots(container) + slots > int(container['slots']):
            abort(400, description="Destination container has insufficient free slots.")
        source_items = json.loads(self.character.items or '[]')
        target_items = json.loads(recipient.items or '[]')
        if any(str(existing['id']) == str(item_id) for existing in target_items):
            abort(409, description="Item already exists in the destination.")
        item['location'] = int(container_id)
        self.character.items = json.dumps([it for it in source_items if str(it['id']) != str(item_id)])
        recipient.items = json.dumps(target_items + [item])
        if commit:
            db.session.commit()
        self.parse(self.character)
        return item

    # move item to selected party container
    def move_item_to_party(self, item_id: str, container_id: int = 0) -> dict[str, Any]:
        character = self.character
        if not isinstance(character, Character):
            abort(400, description="Only a character moves items to its party.")
        party = db.session.get(Party, character.party_id) if character.party_id else None
        if not party or character.id not in json.loads(party.members or '[]'):
            abort(400, description="Character does not belong to this party.")
        return self.transfer_item(item_id, party, container_id)

    # remove items from party storage
    def remove_items_from_party(self, char_items: list[dict[str, Any]]) -> None:
        if not isinstance(self.character, Character):
            return
        party = Party.query.filter_by(id=self.character.party_id).first()
        if not party:
            return
        keys = []
        for it in char_items:
            key = str(it["id"]) + "~" + it["name"]
            keys.append(key)
        items = json.loads(party.items or '[]')
        result = []
        for it in items:
            k = str(it["id"]) + "~" + it["name"]
            if k not in keys:
                result.append(it)
        party.items = json.dumps(result)
        db.session.commit()

    # move item from party storage to a current member's main inventory
    def move_item_to_user(self, item_id: str, user_id: int) -> dict[str, Any]:
        character = db.session.get(Character, user_id)
        if (
            not isinstance(self.character, Party)
            or not character
            or character.party_id != self.character.id
            or character.id not in json.loads(self.character.members or '[]')
        ):
            abort(400, description="Destination character does not belong to this party.")
        return self.transfer_item(item_id, character, 0)

    # remove items from characters
    def remove_items_from_characters(self, char_items: list[dict[str, Any]]) -> None:
        if not isinstance(self.character, Party):
            return
        party = Party.query.filter_by(id=self.character.id).first()
        if not party:
            return
        keys = []
        for it in char_items:
            key = str(it["id"]) + "~" + it["name"]
            keys.append(key)
        members_list = json.loads(party.members) if party.members and party.members.strip() else []
        for member_id in members_list:
            character = Character.query.filter_by(id=member_id).first()
            if character:
                items = json.loads(character.items)
                result = []
                for it in items:
                    k = str(it["id"]) + "~" + it["name"]
                    if k not in keys:
                        result.append(it)
                character.items = json.dumps(result)
                db.session.commit()

    def compute_armor(self) -> int:
        return system().armor_value(self.get_items_for_container(0, False))

    def print(self) -> None:
        print(self.containers)

"""DA 2062 screen: print hand receipts in batches, one per selected weapon.

Each lists the weapon, any optic assigned to it, and the ticked additional
items. TO is whoever the weapon is assigned to on the MAL. If there is no one, or
the switch for it is off, TO is left blank to be written in.
"""

from __future__ import annotations

from rich.markup import escape
from rich.text import Text

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Header, Input, Label, Select, Static, Switch

from arms import da2062, db
from arms.button import Button
from arms.screens.personnel import format_personnel_display
from arms.screens.print_modal import PrintModal
from arms.screens.weapons import STATUS_LABELS
from arms.selectable import CheckableDataTable
from arms.sortable import FilterInput
from arms.toggle import TextSwitch

_FROM_SETTING = "hand_receipt_from"
_FILL_TO_SETTING = "hand_receipt_fill_to"  # "off", or anything else (so also unset) for on


def parse_quantity(text: str) -> int | None:
    """A typed QTY AUTH, 1 if blank, or None if it isn't a valid one."""
    try:
        quantity = int(text or "1")
    except ValueError:
        return None
    return quantity if 1 <= quantity <= 9999 else None


class PrintHandReceiptsModal(PrintModal):
    job_title = da2062.TITLE
    short_name = "DA2062"
    sides = "one-sided"  # or one weapon's form could end up on the back of another's

    def __init__(self, receipts: list[da2062.Receipt], issued_from: str) -> None:
        super().__init__()
        self.receipts = receipts
        self.issued_from = issued_from
        count = len(receipts)
        self.heading = f"Print {count} DA 2062{'s' if count != 1 else ''}"

    def build_pdf(self) -> bytes:
        return da2062.build_pdf(self.receipts, self.issued_from)


class ReceiptItemModal(ModalScreen[bool]):
    """Add an additional item, or edit one if given its row."""

    def __init__(self, item=None) -> None:
        super().__init__()
        self.item = item

    def compose(self) -> ComposeResult:
        item = self.item
        with VerticalScroll(classes="form-box tight"):
            yield Static("Edit Item" if item else "Add Item", classes="stats")
            yield Input(item["description"] if item else "", placeholder="Item (e.g. Magazine, 30 rd)", id="description")
            yield Input(str(item["quantity"]) if item else "", placeholder="QTY AUTH (blank = 1)", id="quantity")
            yield Input(item["unit"] if item else "EA", placeholder="UI (blank = EA)", id="unit")
            yield Input(
                item["material_number"] if item else "",
                placeholder="Material number (optional)",
                id="material_number",
            )
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Save", id="save", variant="primary")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        # Placeholders disappear once a box is filled in, so label them too.
        for field, title in (
            ("description", "Item"), ("quantity", "QTY AUTH"), ("unit", "UI"),
            ("material_number", "Material number"),
        ):  # fmt: skip
            self.query_one(f"#{field}", Input).border_title = title

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(False)
        elif event.button.id == "save":
            self._save()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._save()

    def _save(self) -> None:
        error = self.query_one("#error", Label)
        values = {i.id: i.value.strip() for i in self.query(Input)}
        if not values["description"]:
            error.update("Enter the item.")
            return
        quantity = parse_quantity(values["quantity"])
        if quantity is None:
            error.update("The quantity must be a whole number, 1 or more.")
            return
        unit = values["unit"].upper() or "EA"
        if len(unit) > 4:
            error.update("UI is a short code, such as EA or SE.")
            return
        db.save_receipt_item(
            self.app.conn, self.item["id"] if self.item else None,
            values["description"], quantity, unit, values["material_number"],
        )  # fmt: skip
        self.dismiss(True)


class MaterialNumbersModal(ModalScreen[None]):
    """Sets the material number (NSN) of each weapon and optic type."""

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="form-box tight"):
            yield Static(
                "Material number (NSN) for each type of weapon and optic, for DA 2062s and 3749s.",
                classes="stats",
            )
            yield Select([], id="item_type", prompt="Select a weapon or optic type")
            yield Input(placeholder="Material number (blank to clear)", id="material_number")
            yield Label("", id="error", classes="error")
            yield Label("", id="status", classes="status", markup=False)
            with Horizontal(classes="actions"):
                yield Button("&Save", id="save", variant="primary")
                yield Button("&Done", id="done")

    def on_mount(self) -> None:
        self._load_types()

    def _load_types(self) -> None:
        """Types still without a number are marked, to show what's left."""
        select = self.query_one("#item_type", Select)
        current = None if select.is_blank() else select.value
        numbers = db.get_material_numbers(self.app.conn)
        select.set_options(
            [
                (Text(f"{name} - {numbers.get(db.item_type_key(name), 'not set')}"), name)
                for name in db.list_item_types(self.app.conn)
            ]
        )
        if current is not None:
            select.value = current

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.is_blank():
            return
        numbers = db.get_material_numbers(self.app.conn)
        self.query_one("#material_number", Input).value = numbers.get(
            db.item_type_key(str(event.value)), ""
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "done":
            self.dismiss(None)
        elif event.button.id == "save":
            self._save()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._save()

    def _save(self) -> None:
        select = self.query_one("#item_type", Select)
        error = self.query_one("#error", Label)
        if select.is_blank():
            error.update("Select a weapon or optic type.")
            return
        error.update("")
        number = self.query_one("#material_number", Input).value.strip()
        db.set_material_number(self.app.conn, select.value, number)
        self.query_one("#status", Label).update(f"Saved {select.value}.")
        self._load_types()


class HandReceiptsScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel"):
            yield Static(id="summary", classes="stats")
            yield FilterInput("receipt_weapons", "Filter by stock #, serial, nomenclature, name, or optic...")
            yield CheckableDataTable(id="receipt_weapons", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("Select &All", id="select_all")
                yield Button("Select &None", id="select_none")
            yield Label("FROM:")
            yield Input(
                db.get_setting(self.app.conn, _FROM_SETTING),
                placeholder="FROM box (e.g. HHC Arms Room)",
                id="issued_from",
            )
            with Horizontal(classes="field-row"):
                yield Label("Fill in TO with the assigned person:")
                yield TextSwitch(db.get_setting(self.app.conn, _FILL_TO_SETTING) != "off", id="fill_to")
            yield Label("Additional items (Space to include or leave out):")
            yield CheckableDataTable(id="extra_items", cursor_type="row")
            with Horizontal(classes="actions"):
                yield Button("A&dd Item...", id="add_item")
                yield Button("&Edit Item...", id="edit_item")
                yield Button("&Remove Item", id="remove_item")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Print / PDF...", id="print_receipts", variant="primary")
                yield Button("&Material Numbers...", id="material_numbers")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        weapons = self.query_one("#receipt_weapons", CheckableDataTable)
        weapons.add_columns("Sel", "Stock #", "Serial", "Nomenclature", "Assigned To", "Optic", "Status")
        self.query_one("#extra_items", DataTable).add_columns("Sel", "Item", "QTY", "UI", "Material #")
        optics: dict[int, list[str]] = {}
        for optic in db.list_optics(self.app.conn):
            optics.setdefault(optic["assigned_item_id"], []).append(
                f"{optic['optic_type']} {optic['serial_number']}"
            )
        rows = []
        for w in db.list_weapons_with_mal(self.app.conn):
            assigned_to = (
                format_personnel_display(
                    w["personnel_name"], w["personnel_rank"] or "", w["personnel_section"] or ""
                )
                if w["assigned_personnel_id"]
                else ""
            )
            optic = ", ".join(optics.get(w["id"], []))
            cells = (
                "", w["stock_number"], w["serial_number"], w["nomenclature"], assigned_to, optic,
                STATUS_LABELS.get(w["status"], w["status"]),
            )  # fmt: skip
            rows.append((cells, str(w["id"]), " ".join(cells[:6])))
        weapons.load_rows(rows)
        self._reload_items()
        self._update_summary()
        weapons.focus()

    def _reload_items(self) -> None:
        table = self.query_one("#extra_items", CheckableDataTable)
        row = table.cursor_row
        items = db.list_receipt_items(self.app.conn)
        # escape(): free text, and cells treat [brackets] as markup.
        table.load_rows(
            (
                (
                    "", escape(i["description"]), i["quantity"], escape(i["unit"]),
                    escape(i["material_number"]),
                ),
                str(i["id"]),
                "",
            )
            for i in items
        )  # fmt: skip
        table.set_checked({str(i["id"]) for i in items if i["included"]})
        table.move_cursor(row=row)

    def _update_summary(self) -> None:
        count = len(self.query_one("#receipt_weapons", CheckableDataTable).checked)
        self.query_one("#summary", Static).update(
            f"One form per weapon. Space or click to select. [b]Selected: {count}[/b]"
        )

    def on_checkable_data_table_checked_changed(self, event: CheckableDataTable.CheckedChanged) -> None:
        if event.data_table.id == "receipt_weapons":
            self._update_summary()
        else:
            db.set_included_receipt_items(self.app.conn, {int(key) for key in event.data_table.checked})

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "issued_from":
            db.set_setting(self.app.conn, _FROM_SETTING, event.value.strip())

    def on_switch_changed(self, event: Switch.Changed) -> None:
        db.set_setting(self.app.conn, _FILL_TO_SETTING, "on" if event.value else "off")

    def _selected_item(self):
        table = self.query_one("#extra_items", DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        items = db.list_receipt_items(self.app.conn)
        return next((i for i in items if str(i["id"]) == row_key.value), None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        weapons = self.query_one("#receipt_weapons", CheckableDataTable)
        error = self.query_one("#error", Label)
        error.update("")
        if button_id == "back":
            self.app.pop_screen()
        elif button_id == "select_all":
            weapons.action_check_all()
        elif button_id == "select_none":
            weapons.set_checked(set())
        elif button_id == "material_numbers":
            self.app.push_screen(MaterialNumbersModal())
        elif button_id == "add_item":
            self.app.push_screen(ReceiptItemModal(), self._on_item_saved)
        elif button_id in ("edit_item", "remove_item"):
            item = self._selected_item()
            if item is None:
                error.update("There is no additional item yet - use Add Item.")
            elif button_id == "edit_item":
                self.app.push_screen(ReceiptItemModal(item), self._on_item_saved)
            else:
                db.delete_receipt_item(self.app.conn, item["id"])
                self._reload_items()
        elif button_id == "print_receipts":
            if not weapons.checked:
                error.update("Select at least one weapon above.")
                return
            receipts = da2062.hand_receipts(
                self.app.conn,
                {int(key) for key in weapons.checked},
                fill_to=self.query_one("#fill_to", Switch).value,
            )
            issued_from = self.query_one("#issued_from", Input).value.strip()
            self.app.push_screen(PrintHandReceiptsModal(receipts, issued_from))

    def _on_item_saved(self, saved: bool) -> None:
        if saved:
            self._reload_items()

    def action_go_back(self) -> None:
        self.app.pop_screen()

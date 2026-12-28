"""Inventories screen: print the opening and closing inventory, a pair of
DA 2062s listing the same items.

The items are kept only here. They're what the arms room counts, such as "M4
Carbine" with how many there should be, so they needn't match the weapons and
optics in ARMS. Those are only shown in the corner, to copy from.
"""

from __future__ import annotations

from rich.markup import escape

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Footer, Header, Input, Label, Static

from arms import da2062, db
from arms.button import Button
from arms.screens.hand_receipts import parse_quantity
from arms.screens.print_modal import PrintModal
from arms.sortable import SortableDataTable


class PrintInventoriesModal(PrintModal):
    job_title = "Opening and Closing Inventory"
    short_name = "Inventories"
    heading = "Print the opening and closing inventory (DA 2062)"

    def __init__(self, receipts: list[da2062.Receipt]) -> None:
        super().__init__()
        self.receipts = receipts
        # Only a continuation page goes on the back. The forms are landscape,
        # so the short edge is the one to turn them over by, like a book.
        self.double_sided = any(da2062.page_count(receipt) > 1 for receipt in receipts)
        self.sides = "two-sided-short-edge" if self.double_sided else "one-sided"

    def build_pdf(self) -> bytes:
        return da2062.build_pdf(self.receipts, da2062.INVENTORY_FROM, separate_sheets=self.double_sided)


class InventoryItemModal(ModalScreen[bool]):
    """Add an inventory item, or edit one if given its row. `copy_from` fills
    in the form for a new one."""

    def __init__(self, item=None, copy_from: dict | None = None) -> None:
        super().__init__()
        self.item = item
        self.copy_from = copy_from

    def compose(self) -> ComposeResult:
        item = self.item or self.copy_from
        with VerticalScroll(classes="form-box tight"):
            yield Static("Edit Item" if self.item else "Add Item", classes="stats")
            yield Input(
                item["stock_number"] if item else "",
                placeholder="Stock number, e.g. 1005-01-231-0973 (optional)",
                id="stock_number",
            )
            yield Input(item["description"] if item else "", placeholder="Item description", id="description")
            yield Input(str(item["quantity"]) if item else "", placeholder="QTY AUTH (blank = 1)", id="quantity")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions"):
                yield Button("&Save", id="save", variant="primary")
                yield Button("&Cancel", id="cancel")

    def on_mount(self) -> None:
        # Placeholders disappear once a box is filled in, so label them too.
        for field, title in (
            ("stock_number", "Stock number"), ("description", "Item description"), ("quantity", "QTY AUTH"),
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
            error.update("Enter the item description.")
            return
        quantity = parse_quantity(values["quantity"])
        if quantity is None:
            error.update("The quantity must be a whole number, 1 or more.")
            return
        db.save_inventory_item(
            self.app.conn, self.item["id"] if self.item else None,
            values["stock_number"], values["description"], quantity,
        )  # fmt: skip
        self.dismiss(True)


class InventoriesScreen(Screen):
    BINDINGS = [("escape", "go_back", "Back")]

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(classes="panel", id="inventories"):
            with Horizontal(id="inventory_top"):
                yield Static(
                    "Prints an opening and closing inventory of the items below. "
                    "Enter on a type at the right copies it to them.",
                    id="inventory_help",
                )
                yield SortableDataTable(id="arms_counts", cursor_type="row")
            yield SortableDataTable(id="inventory_items", cursor_type="row")
            yield Label("", id="error", classes="error")
            with Horizontal(classes="actions compact"):
                yield Button("&Print...", id="print_inventories", variant="primary")
                yield Button("&Add...", id="add_item")
                yield Button("&Edit...", id="edit_item")
                yield Button("&Remove", id="remove_item")
                yield Button("Move &Up", id="move_up")
                yield Button("Move &Down", id="move_down")
                yield Button("&Back", id="back")
        yield Footer()

    def on_mount(self) -> None:
        counts = self.query_one("#arms_counts", SortableDataTable)
        counts.add_columns("In ARMS", "Material #", "Count")
        self._counts = db.list_item_counts(self.app.conn)
        counts.load_rows(
            ((escape(name), escape(number), count), str(n), "")
            for n, (name, number, count) in enumerate(self._counts)
        )
        table = self.query_one("#inventory_items", SortableDataTable)
        table.add_columns("Stock Number", "Item Description", "QTY AUTH")
        self._reload()
        table.focus()

    def _reload(self, select: int | None = None) -> None:
        """Shows the items in the order they print. The cursor goes to the
        item with the id `select`, or stays in the same row."""
        table = self.query_one("#inventory_items", SortableDataTable)
        row = table.cursor_row
        # escape(): free text, and cells treat [brackets] as markup.
        table.load_rows(
            ((escape(i["stock_number"]), escape(i["description"]), i["quantity"]), str(i["id"]), "")
            for i in db.list_inventory_items(self.app.conn)
        )
        if select is not None:
            row = table.get_row_index(str(select))
        table.move_cursor(row=row)

    def _selected_item(self):
        table = self.query_one("#inventory_items", SortableDataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        items = db.list_inventory_items(self.app.conn)
        return next((i for i in items if str(i["id"]) == row_key.value), None)

    def on_data_table_row_selected(self, event: SortableDataTable.RowSelected) -> None:
        if event.data_table.id == "arms_counts":
            name, number, count = self._counts[int(event.row_key.value)]
            copy = {"stock_number": number, "description": name, "quantity": count}
            self.app.push_screen(InventoryItemModal(copy_from=copy), self._on_item_saved)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        error = self.query_one("#error", Label)
        error.update("")
        if button_id == "back":
            self.app.pop_screen()
        elif button_id == "add_item":
            self.app.push_screen(InventoryItemModal(), self._on_item_saved)
        elif button_id in ("edit_item", "remove_item", "move_up", "move_down"):
            item = self._selected_item()
            if item is None:
                error.update("There is no item selected. Use Add to add one.")
            elif button_id == "edit_item":
                self.app.push_screen(InventoryItemModal(item), self._on_item_saved)
            elif button_id in ("move_up", "move_down"):
                db.move_inventory_item(self.app.conn, item["id"], -1 if button_id == "move_up" else 1)
                self._reload(select=item["id"])
            else:
                db.delete_inventory_item(self.app.conn, item["id"])
                self._reload()
        elif button_id == "print_inventories":
            receipts = da2062.inventories(self.app.conn)
            if not receipts[0].items:
                error.update("Add the items to inventory first.")
                return
            self.app.push_screen(PrintInventoriesModal(receipts))

    def _on_item_saved(self, saved: bool | None) -> None:
        if saved:
            self._reload()

    def action_go_back(self) -> None:
        self.app.pop_screen()

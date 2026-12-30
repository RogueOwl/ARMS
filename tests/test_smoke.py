"""End-to-end smoke test: drives the real TUI through every screen via Textual's Pilot.

There's no unit-test layer here on purpose - this exercises the actual
ArmsApp (same code path as a real user) to catch navigation/layout bugs
that unit tests on db.py alone would miss. See CLAUDE.md's "Known layout
gotcha" section for why app.run_test() uses a generous terminal size.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import ctypes
import errno
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from textual import events
from textual.widgets import Button, DataTable, Input, Label, Select, Static, Switch, TextArea

from arms import auth as _auth
from arms import backup as _backup
from arms import branding as _branding
from arms import db as _db
from arms import mtp as _mtp
from arms import storage as _storage
from arms import system as _system
from arms.app import ArmsApp
from arms.screens.login import LoginScreen
from arms.screens.optics import AssignOpticModal
from arms.selectable import CheckableDataTable


_ids_test_due = _db.ids_test_due


@pytest.fixture(autouse=True)
def _no_ids_reminder(monkeypatch):
    """It would cover the Dashboard after every login."""
    monkeypatch.setattr(_db, "ids_test_due", lambda conn, user_id: False)


@contextlib.contextmanager
def _redirected_banner_path():
    """Every test that boots ArmsApp must use this - LoginScreen/BootstrapScreen
    read the real /opt/arms/banner.txt otherwise, and a custom banner there
    (even just an oversized one, let alone a test writing to it) can push the
    login form off-screen or pollute the real file. Not just for the Branding
    screen test specifically - any test that reaches Bootstrap/Login needs this."""
    with tempfile.TemporaryDirectory() as banner_tmp:
        old_banner_path = os.environ.get("ARMS_BANNER_PATH")
        os.environ["ARMS_BANNER_PATH"] = str(Path(banner_tmp) / "banner.txt")
        try:
            yield
        finally:
            if old_banner_path is None:
                os.environ.pop("ARMS_BANNER_PATH", None)
            else:
                os.environ["ARMS_BANNER_PATH"] = old_banner_path


def test_full_workflow():
    with _redirected_banner_path():
        asyncio.run(_run_smoke())


async def _run_smoke():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            # Bootstrap screen: create first armorer
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()
            assert app.current_user is not None, "login after bootstrap failed"

            # Dashboard -> Weapons -> batch-add two weapons at once, with a
            # sequential stock number (R005 -> R005, R006)
            await pilot.click("#weapons")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#stock_number", Input).value = "R005"
            app.screen.query_one("#serial", Input).value = "SN-001, SN-002"
            app.screen.query_one("#nomenclature", Input).value = "M4 Carbine"
            await pilot.click("#add")
            await pilot.pause()
            table = app.screen.query_one("#weapons_table", DataTable)
            assert table.row_count == 2, f"expected 2 weapons from batch-add, got {table.row_count}"
            weapon1 = _db.get_weapon_by_serial(app.conn, "SN-001")
            weapon2 = _db.get_weapon_by_serial(app.conn, "SN-002")
            assert weapon1["stock_number"] == "R005", f"expected R005, got {weapon1['stock_number']}"
            assert weapon2["stock_number"] == "R006", f"expected R006, got {weapon2['stock_number']}"

            # Back to dashboard
            await pilot.click("#back")
            await pilot.pause()

            # Add personnel via Personnel screen, then edit them
            await pilot.click("#personnel")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#full_name", Input).value = "Smith"
            await pilot.click("#add")
            await pilot.pause()
            ptable = app.screen.query_one("#personnel_table", DataTable)
            assert ptable.row_count == 1, f"expected 1 personnel, got {ptable.row_count}"

            await pilot.click("#edit")
            await pilot.pause()
            app.screen.query_one("#rank", Input).value = "SGT"
            app.screen.query_one("#section", Input).value = "1st Platoon"
            await pilot.click("#save")
            await pilot.pause()
            edited = _db.get_personnel(app.conn, 1)
            assert edited["section"] == "1st Platoon", "personnel edit did not persist"
            await pilot.click("#back")
            await pilot.pause()

            # Optics: batch-add two, assign one to a weapon
            await pilot.click("#optics")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#serial", Input).value = "ACOG-001, ACOG-002"
            app.screen.query_one("#optic_type", Input).value = "ACOG"
            await pilot.click("#add")
            await pilot.pause()
            otable = app.screen.query_one("#optics_table", DataTable)
            assert otable.row_count == 2, f"expected 2 optics from batch-add, got {otable.row_count}"

            await pilot.click("#assign")
            await pilot.pause()
            app.screen.query_one("#item", Select).value = 1
            await pilot.click("#assign")
            await pilot.pause()
            optic_row = _db.get_optic_by_serial(app.conn, "ACOG-001")
            assert optic_row["assigned_item_id"] == 1, "optic assignment did not persist"

            # One optic per weapon: ACOG-002's assign dropdown must not offer
            # weapon 1, which now holds ACOG-001.
            otable.move_cursor(row=1)
            await pilot.pause()
            await asyncio.sleep(0.6)  # avoid double-click coalescing on #assign
            await pilot.click("#assign")
            await pilot.pause()
            assert isinstance(app.screen, AssignOpticModal)
            offered = [value for _, value in app.screen.query_one("#item", Select)._options]
            assert 1 not in offered, f"weapon with an optic still offered: {offered}"
            # Regression: Assign with no weapon picked used to crash (the
            # empty Select's NULL slipped past an `== Select.BLANK` check).
            app.screen.query_one("#assign", Button).press()
            await pilot.pause()
            assert isinstance(app.screen, AssignOpticModal), "modal should stay open"
            assert "Select a weapon" in str(app.screen.query_one("#error", Label).render())
            assert _db.get_optic_by_serial(app.conn, "ACOG-002")["assigned_item_id"] is None
            await pilot.click("#cancel")
            await pilot.pause()
            await pilot.click("#back")
            await pilot.pause()

            # Weapons screen should now show the assigned optic
            await pilot.click("#weapons")
            await pilot.pause()
            weapons_table = app.screen.query_one("#weapons_table", DataTable)
            optic_cell = weapons_table.get_cell_at((0, 4))
            assert "ACOG-001" in str(optic_cell), f"expected assigned optic in weapons table, got {optic_cell!r}"
            await pilot.click("#back")
            await pilot.pause()

            # Sign-out flow: signed_out_at should be pre-filled, and back-datable
            await pilot.click("#signout")
            await pilot.pause()
            weapons_table = app.screen.query_one("#weapons_table", DataTable)
            assert weapons_table.row_count == 2, f"expected 2 available weapons, got {weapons_table.row_count}"
            assert str(weapons_table.get_cell_at((0, 0))) == "R005", \
                "sign-out weapon list should show stock number, not the internal id"
            assert str(weapons_table.get_cell_at((0, 3))) == "", \
                "a weapon never signed out should show a blank Last Signed Out"
            signed_out_at_input = app.screen.query_one("#signed_out_at", Input)
            assert signed_out_at_input.value, "signed_out_at should be pre-filled with the current date"
            signed_out_at_input.value = "2026-01-01"
            select = app.screen.query_one("#personnel", Select)
            select.value = 1  # personnel id 1
            app.screen.query_one("#condition_out", Input).value = "serviceable"
            await pilot.click("#signout")
            await pilot.pause()
            open_signout = _db.get_open_signout_for_item(app.conn, 1)
            assert open_signout["signed_out_at"] == "2026-01-01", "back-dated sign-out did not persist"
            # Sign-out stays on its own screen for the next weapon, with the
            # signed-out weapon gone from the list.
            assert app.screen.__class__.__name__ == "SignOutScreen"
            assert all(str(weapons_table.get_cell_at((r, 0))) != "R005" for r in range(weapons_table.row_count))
            assert app.screen.query_one("#signed_out_at", Input).value == "2026-01-01", \
                "the date should carry over to the next sign-out"
            await pilot.click("#back")
            await pilot.pause()

            # Sign-in flow: signed_in_at should be pre-filled, and back-datable
            await pilot.click("#signin")
            await pilot.pause()
            so_table = app.screen.query_one("#signouts_table", DataTable)
            assert so_table.row_count == 1, f"expected 1 open signout, got {so_table.row_count}"
            assert str(so_table.get_cell_at((0, 1))) == "R005", \
                "sign-in list should show stock number, not the internal id"
            assert str(so_table.get_cell_at((0, 5))) == "SGT Smith (1st Platoon)", \
                "sign-in list should show 'Rank Name (Section)', not just the name"
            signed_in_at_input = app.screen.query_one("#signed_in_at", Input)
            assert signed_in_at_input.value, "signed_in_at should be pre-filled with the current date"
            signed_in_at_input.value = "2026-01-02"
            app.screen.query_one("#condition_in", Input).value = "serviceable"
            await pilot.click("#signin")
            await pilot.pause()
            so_table = app.screen.query_one("#signouts_table", DataTable)
            assert so_table.row_count == 0, f"expected 0 open signouts after sign-in, got {so_table.row_count}"
            await pilot.click("#back")
            await pilot.pause()

            # Back on Sign Out, the returned weapon shows its (back-dated)
            # last sign-out date.
            await pilot.click("#signout")
            await pilot.pause()
            weapons_table = app.screen.query_one("#weapons_table", DataTable)
            r005 = [r for r in range(weapons_table.row_count) if str(weapons_table.get_cell_at((r, 0))) == "R005"]
            assert r005 and str(weapons_table.get_cell_at((r005[0], 3))) == "2026-01-01", \
                "Last Signed Out should show the most recent sign-out date"
            await pilot.click("#back")
            await pilot.pause()

            # Maintenance flow: back-dated open/close timestamps
            await pilot.click("#maintenance")
            await pilot.pause()
            mweapons_table = app.screen.query_one("#weapons_table", DataTable)
            assert mweapons_table.row_count == 2
            assert str(mweapons_table.get_cell_at((0, 1))) == "R005", \
                "maintenance weapon list should show stock number, not the internal id"
            assert str(mweapons_table.get_cell_at((0, 0))) == "", \
                "nothing should be ticked by default"
            assert str(mweapons_table.get_cell_at((1, 0))) == "", \
                "the unselected row should not be marked"
            await pilot.click("#send")
            await pilot.pause()
            opened_at_input = app.screen.query_one("#opened_at", Input)
            assert opened_at_input.value, "opened_at should be pre-filled with the current date"
            opened_at_input.value = "2026-01-03"
            app.screen.query_one("#description", Input).value = "needs cleaning"
            await pilot.click("#send")
            await pilot.pause()
            service_table = app.screen.query_one("#service_table", DataTable)
            assert service_table.row_count == 1, f"expected 1 open service record, got {service_table.row_count}"
            assert str(service_table.get_cell_at((0, 1))) == "R005", \
                "open service record list should show stock number, not the internal id"
            assert str(service_table.get_cell_at((0, 0))) == "", \
                "nothing should be ticked by default"

            await pilot.click("#return")
            await pilot.pause()
            closed_at_input = app.screen.query_one("#closed_at", Input)
            assert closed_at_input.value, "closed_at should be pre-filled with the current date"
            closed_at_input.value = "2026-01-04"
            app.screen.query_one("#resolution", Input).value = "cleaned and inspected"
            await pilot.click("#close")
            await pilot.pause()
            service_table = app.screen.query_one("#service_table", DataTable)
            assert service_table.row_count == 0, f"expected 0 open service records, got {service_table.row_count}"
            await pilot.click("#back")
            await pilot.pause()

            # History screen - also verify the back-dated timestamps actually landed
            await pilot.click("#weapons")
            await pilot.pause()
            await pilot.click("#history")
            await pilot.pause()
            sh_table = app.screen.query_one("#signout_history", DataTable)
            sv_table = app.screen.query_one("#service_history", DataTable)
            assert sh_table.row_count == 1, f"expected 1 signout history row, got {sh_table.row_count}"
            assert sv_table.row_count == 1, f"expected 1 service history row, got {sv_table.row_count}"
            assert str(sh_table.get_cell_at((0, 0))) == "SGT Smith (1st Platoon)", \
                "weapon history should show 'Rank Name (Section)', not just the name"
            assert str(sh_table.get_cell_at((0, 1))) == "ACOG ACOG-001"
            assert str(sh_table.get_cell_at((0, 2))) == "2026-01-01"
            assert str(sh_table.get_cell_at((0, 4))) == "2026-01-02"
            assert str(sv_table.get_cell_at((0, 0))) == "2026-01-03"
            assert str(sv_table.get_cell_at((0, 3))) == "2026-01-04"

            # Back to Weapons: edit the serial of weapon 2 (no history)
            await pilot.click("#back")
            await pilot.pause()
            weapons_table = app.screen.query_one("#weapons_table", DataTable)
            weapons_table.move_cursor(row=1)  # SN-002 sorts after SN-001
            await pilot.click("#edit")
            await pilot.pause()
            app.screen.query_one("#serial", Input).value = "SN-002-EDITED"
            await pilot.click("#save")
            await pilot.pause()
            assert _db.get_weapon(app.conn, 2)["serial_number"] == "SN-002-EDITED", \
                "serial edit did not persist"

            # Deleting weapon 1 (has sign-out/maintenance history) must be blocked
            weapons_table.move_cursor(row=0)
            await pilot.click("#delete")
            await pilot.pause()
            error_label = app.screen.query_one("#error", Label)
            assert "history" in str(error_label.content), "expected delete to be blocked by history"
            assert weapons_table.row_count == 2, "weapon with history should not have been deleted"

            # Deleting weapon 2 (no history) should work after confirming.
            # A short real-time sleep here breaks Textual's double-click
            # coalescing window - two pilot.click()s on the exact same button
            # position in a row can otherwise register as a double-click and
            # the second Button.Pressed never fires (see CLAUDE.md).
            await asyncio.sleep(0.6)
            weapons_table.move_cursor(row=1)
            await pilot.click("#delete")
            await pilot.pause()
            await pilot.click("#confirm")
            await pilot.pause()
            weapons_table = app.screen.query_one("#weapons_table", DataTable)
            assert weapons_table.row_count == 1, f"expected 1 weapon after delete, got {weapons_table.row_count}"
            assert _db.get_weapon(app.conn, 2) is None, "deleted weapon should be gone"

            # Back to Dashboard, then Branding: set a custom banner, confirm
            # it's saved and shown on the login screen after logout, then
            # reset it back to the default.
            await pilot.click("#back")
            await pilot.pause()
            await pilot.click("#branding")
            await pilot.pause()
            app.screen.query_one("#banner_text", TextArea).text = "UNIT CUSTOM BANNER"
            await pilot.click("#save")
            await pilot.pause()
            assert _branding.get_custom_banner_text() == "UNIT CUSTOM BANNER", \
                "custom banner was not saved to disk"
            await pilot.click("#back")
            await pilot.pause()

            # Logout - the just-saved custom banner should now show on the
            # real login screen.
            await pilot.click("#logout")
            await pilot.pause()
            assert app.current_user is None
            login_banner = app.screen.query_one(".banner", Static)
            assert "UNIT CUSTOM BANNER" in str(login_banner.content), \
                "custom banner did not render on the login screen"

            # Log back in, reset the banner back to the default, and confirm
            # the reset actually removed the custom banner file.
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            await pilot.click("#login")
            await pilot.pause()
            await pilot.click("#branding")
            await pilot.pause()
            await pilot.click("#reset")
            await pilot.pause()
            assert not _branding.get_banner_path().exists(), "reset should delete the custom banner file"
            assert app.screen.query_one("#banner_text", TextArea).text == ""


def test_maintenance_batch_select():
    with _redirected_banner_path():
        asyncio.run(_run_maintenance_batch_select())


async def _run_maintenance_batch_select():
    """Dedicated test for ticking (Space) and range-ticking (Shift+Up/Down)
    several weapons on the Maintenance screen and sending them to
    maintenance together in one batch."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            await pilot.click("#weapons")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#stock_number", Input).value = "B001"
            app.screen.query_one("#serial", Input).value = "BSN-1, BSN-2, BSN-3"
            app.screen.query_one("#nomenclature", Input).value = "M4 Carbine"
            await pilot.click("#add")
            await pilot.pause()
            await pilot.click("#back")
            await pilot.pause()

            await pilot.click("#maintenance")
            await pilot.pause()
            table = app.screen.query_one("#weapons_table", DataTable)
            assert table.row_count == 3, f"expected 3 weapons, got {table.row_count}"

            # Nothing is ticked to start with.
            assert [str(table.get_cell_at((r, 0))) for r in range(3)] == ["", "", ""]

            # Shift+Down twice extends the selection down to cover all 3 rows.
            await pilot.press("shift+down")
            await pilot.pause()
            await pilot.press("shift+down")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 0))) for r in range(3)] == ["*", "*", "*"], \
                "shift+down should extend the selection to every row in between"

            # Shift+Up once shrinks the selection back down by one row.
            await pilot.press("shift+up")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 0))) for r in range(3)] == ["*", "*", ""], \
                "shift+up should shrink the selection back toward the anchor"

            # Plain movement keeps the ticks; Space unticks and ticks one row.
            await pilot.press("up", "down", "down")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 0))) for r in range(3)] == ["*", "*", ""]
            button = app.screen.query_one("#send", Button)
            assert str(button.label) == "Send to Maintenance (2)"
            assert button.content_region.width >= len(str(button.label)), "the count is cut off"
            await pilot.press("up", "space", "down", "space")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 0))) for r in range(3)] == ["*", "", "*"]
            # A new range adds to what was ticked, and shrinking it back leaves that alone.
            await pilot.press("up", "shift+down", "shift+up")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 0))) for r in range(3)] == ["*", "*", "*"]

            assert [str(table.get_cell_at((r, 4))) for r in range(3)] == ["", "", ""], \
                "weapons never sent to maintenance should show a blank Last Maintenance"

            # Send all three to maintenance together.
            await pilot.pause()
            await pilot.click("#send")
            await pilot.pause()
            app.screen.query_one("#description", Input).value = "scheduled service"
            await pilot.click("#send")
            await pilot.pause()

            records = _db.list_open_service_records(app.conn)
            assert len(records) == 3, f"expected all 3 weapons sent to maintenance together, got {len(records)}"
            assert {r["serial_number"] for r in records} == {"BSN-1", "BSN-2", "BSN-3"}

            weapons_table = app.screen.query_one("#weapons_table", DataTable)
            assert weapons_table.row_count == 0, "all 3 weapons should have left the arms-room list"

            # Same multi-select mechanics apply to the open-service-records
            # table: select 2 of the 3 and return them to service together,
            # leaving the third one still in maintenance.
            service_table = app.screen.query_one("#service_table", DataTable)
            assert service_table.row_count == 3
            service_table.focus()
            await pilot.pause()
            await pilot.press("shift+down")
            await pilot.pause()
            assert [str(service_table.get_cell_at((r, 0))) for r in range(3)] == ["*", "*", ""], \
                "shift+down on the service-records table should extend the selection there too"

            await pilot.click("#return")
            await pilot.pause()
            app.screen.query_one("#resolution", Input).value = "inspected and cleared"
            await pilot.click("#close")
            await pilot.pause()

            remaining = _db.list_open_service_records(app.conn)
            assert len(remaining) == 1, f"expected 1 service record left open, got {len(remaining)}"
            assert remaining[0]["serial_number"] == "BSN-3", \
                "only the unselected weapon should still be in maintenance"

            # The two returned weapons are back in the arms-room list, now
            # showing when they last went to maintenance.
            assert weapons_table.row_count == 2
            assert [str(weapons_table.get_cell_at((r, 4))) for r in range(2)] == [_db.now_str()] * 2, \
                "returned weapons should show their last maintenance date"


def test_maintenance_batch_select_survives_header_sort():
    with _redirected_banner_path():
        asyncio.run(_run_maintenance_batch_select_survives_header_sort())


async def _run_maintenance_batch_select_survives_header_sort():
    """Regression test: MaintenanceScreen used to map selected row positions
    straight into self._weapons_in_room by index, which silently assumed
    display order always matched that list's (insertion) order. Clicking a
    column header to sort breaks that assumption - this confirms the fix
    (looking the row up by its key instead) sends the actually-selected
    weapons, not whatever used to be at those positions before the sort."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            # Stock number order (A001, B002, C003) deliberately disagrees
            # with serial order (ZZZ-3, ZZZ-2, ZZZ-1), so sorting by Serial
            # actually changes the displayed order instead of leaving it
            # coincidentally the same.
            _db.create_weapon(app.conn, "C003", "ZZZ-1", "M4 Carbine")
            _db.create_weapon(app.conn, "A001", "ZZZ-3", "M4 Carbine")
            _db.create_weapon(app.conn, "B002", "ZZZ-2", "M4 Carbine")

            await pilot.click("#maintenance")
            await pilot.pause()
            table = app.screen.query_one("#weapons_table", DataTable)
            assert [str(table.get_cell_at((r, 2))) for r in range(3)] == ["ZZZ-3", "ZZZ-2", "ZZZ-1"], \
                "default order should be by stock number: A001, B002, C003"

            # Sort by Serial ascending instead: ZZZ-1, ZZZ-2, ZZZ-3.
            serial_column = table.ordered_columns[2]
            table.post_message(
                DataTable.HeaderSelected(table, serial_column.key, 2, serial_column.label)
            )
            await pilot.pause()
            assert [str(table.get_cell_at((r, 2))) for r in range(3)] == ["ZZZ-1", "ZZZ-2", "ZZZ-3"]

            # Select the first two rows as now displayed (ZZZ-1, ZZZ-2) and
            # send them to maintenance.
            table.focus()
            table.move_cursor(row=0)
            await pilot.pause()
            await pilot.press("shift+down")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 0))) for r in range(3)] == ["*", "*", ""]

            await pilot.click("#send")
            await pilot.pause()
            app.screen.query_one("#description", Input).value = "scheduled service"
            await pilot.click("#send")
            await pilot.pause()

            records = _db.list_open_service_records(app.conn)
            sent_serials = {r["serial_number"] for r in records}
            assert sent_serials == {"ZZZ-1", "ZZZ-2"}, \
                f"expected the two rows actually selected post-sort (ZZZ-1, ZZZ-2), got {sent_serials}"

            remaining_weapon = _db.get_weapon_by_serial(app.conn, "ZZZ-3")
            assert remaining_weapon["status"] == "in_arms_room", \
                "the unselected weapon should not have been sent to maintenance"


def test_maintenance_batch_select_survives_keyboard_sort():
    with _redirected_banner_path():
        asyncio.run(_run_maintenance_batch_select_survives_keyboard_sort())


async def _run_maintenance_batch_select_survives_keyboard_sort():
    """Same regression as test_maintenance_batch_select_survives_header_sort,
    but sorting via the ']' keyboard binding instead of a header click - the
    table already has focus here (MaintenanceScreen auto-focuses it), so no
    pilot.click is used anywhere near the table."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            _db.create_weapon(app.conn, "C003", "ZZZ-1", "M4 Carbine")
            _db.create_weapon(app.conn, "A001", "ZZZ-3", "M4 Carbine")
            _db.create_weapon(app.conn, "B002", "ZZZ-2", "M4 Carbine")

            await pilot.click("#maintenance")
            await pilot.pause()
            table = app.screen.query_one("#weapons_table", DataTable)
            assert [str(table.get_cell_at((r, 2))) for r in range(3)] == ["ZZZ-3", "ZZZ-2", "ZZZ-1"], \
                "default order should be by stock number: A001, B002, C003"

            # Columns are Sel(0), Stock #(1), Serial(2), Nomenclature(3);
            # two ']' presses move from Stock # to Serial and sort by it.
            await pilot.press("]")
            await pilot.pause()
            await pilot.press("]")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 2))) for r in range(3)] == ["ZZZ-1", "ZZZ-2", "ZZZ-3"], \
                "']' pressed twice should land on and sort by the Serial column"

            table.move_cursor(row=0)
            await pilot.pause()
            await pilot.press("shift+down")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 0))) for r in range(3)] == ["*", "*", ""]

            await pilot.click("#send")
            await pilot.pause()
            app.screen.query_one("#description", Input).value = "scheduled service"
            await pilot.click("#send")
            await pilot.pause()

            records = _db.list_open_service_records(app.conn)
            sent_serials = {r["serial_number"] for r in records}
            assert sent_serials == {"ZZZ-1", "ZZZ-2"}, \
                f"expected the two rows actually selected post-sort (ZZZ-1, ZZZ-2), got {sent_serials}"

            remaining_weapon = _db.get_weapon_by_serial(app.conn, "ZZZ-3")
            assert remaining_weapon["status"] == "in_arms_room", \
                "the unselected weapon should not have been sent to maintenance"


def test_quick_sign_out_to_new_personnel():
    with _redirected_banner_path():
        asyncio.run(_run_quick_sign_out_to_new_personnel())


async def _run_quick_sign_out_to_new_personnel():
    """Dedicated test for Sign Out's inline "New Personnel..." field: typing
    rank+name directly into it (no separate dialog) and clicking Sign Out -
    or just pressing Enter in that field - should both add them to the
    roster and sign the weapon out to them in one action."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            await pilot.click("#weapons")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#stock_number", Input).value = "Q001"
            app.screen.query_one("#serial", Input).value = "QSN-1, QSN-2"
            app.screen.query_one("#nomenclature", Input).value = "M4 Carbine"
            await pilot.click("#add")
            await pilot.pause()
            await pilot.click("#back")
            await pilot.pause()

            assert _db.list_personnel(app.conn, active_only=False) == [], \
                "roster should start empty"

            # Typing into "New Personnel..." and clicking Sign Out.
            await pilot.click("#signout")
            await pilot.pause()
            app.screen.query_one("#condition_out", Input).value = "serviceable"
            app.screen.query_one("#new_personnel", Input).value = "CPT Smith"
            await pilot.click("#signout")
            await pilot.pause()

            people = _db.list_personnel(app.conn, active_only=False)
            assert len(people) == 1, f"expected 1 new personnel, got {len(people)}"
            assert people[0]["full_name"] == "Smith"
            assert people[0]["rank"] == "CPT"
            assert app.screen_stack[-1].__class__.__name__ == "SignOutScreen", \
                "sign-out should stay on its screen for the next weapon"
            assert app.screen.query_one("#new_personnel", Input).value == "", \
                "New Personnel... should be cleared after a sign-out"

            weapon1 = _db.get_weapon_by_serial(app.conn, "QSN-1")
            open_signout = _db.get_open_signout_for_item(app.conn, weapon1["id"])
            assert open_signout is not None, "weapon should be signed out"
            assert open_signout["personnel_id"] == people[0]["id"]
            assert open_signout["condition_out"] == "serviceable"

            # Pressing Enter in "New Personnel..." should submit immediately
            # too, without a separate click on Sign Out. Condition carried
            # over from the previous sign-out on this same screen.
            assert app.screen.query_one("#condition_out", Input).value == "serviceable"
            new_personnel_input = app.screen.query_one("#new_personnel", Input)
            new_personnel_input.value = "1LT Johnson"
            new_personnel_input.focus()
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()

            people = _db.list_personnel(app.conn, active_only=False)
            assert len(people) == 2, f"expected 2 personnel total, got {len(people)}"
            johnson = next(p for p in people if p["full_name"] == "Johnson")
            assert johnson["rank"] == "1LT"
            assert app.screen_stack[-1].__class__.__name__ == "SignOutScreen", \
                "pressing Enter in New Personnel... should complete the sign-out"

            weapon2 = _db.get_weapon_by_serial(app.conn, "QSN-2")
            open_signout2 = _db.get_open_signout_for_item(app.conn, weapon2["id"])
            assert open_signout2 is not None, "second weapon should be signed out"
            assert open_signout2["personnel_id"] == johnson["id"]


def test_sign_in_with_send_to_maintenance_flag():
    with _redirected_banner_path():
        asyncio.run(_run_sign_in_with_send_to_maintenance_flag())


async def _run_sign_in_with_send_to_maintenance_flag():
    """Regression test: checking "Send to maintenance" during sign-in must
    create a real open service record, not just flip the weapon's status -
    otherwise it vanishes from both the Weapons-in-arms-room list and the
    Maintenance screen's service-records list, with no way to return it to
    service through the UI."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            await pilot.click("#weapons")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#stock_number", Input).value = "M001"
            app.screen.query_one("#serial", Input).value = "MSN-1"
            app.screen.query_one("#nomenclature", Input).value = "M4 Carbine"
            await pilot.click("#add")
            await pilot.pause()
            await pilot.click("#back")
            await pilot.pause()

            await pilot.click("#signout")
            await pilot.pause()
            app.screen.query_one("#condition_out", Input).value = "serviceable"
            app.screen.query_one("#new_personnel", Input).value = "CPT Smith"
            await pilot.click("#signout")
            await pilot.pause()
            await pilot.click("#back")
            await pilot.pause()

            # Sign it back in, flagging it for maintenance without a
            # description first - that should be rejected.
            await pilot.click("#signin")
            await pilot.pause()
            maintenance_description = app.screen.query_one("#maintenance_description", Input)
            assert maintenance_description.display is False, \
                "the maintenance description field should start hidden (switch is off)"
            await pilot.click("#send_to_maintenance")
            await pilot.pause()
            assert maintenance_description.display is True, \
                "checking Send to maintenance should reveal the description field"
            await pilot.click("#signin")
            await pilot.pause()
            error_label = app.screen.query_one("#error", Label)
            assert "issue" in str(error_label.content).lower(), \
                "expected a validation error for missing maintenance description"
            assert _db.list_open_signouts(app.conn) != [], \
                "sign-in should not have gone through without a description"

            # Now with a description, it should go through. A real sleep
            # (not pilot.pause()) is needed here - two pilot.click()s on the
            # exact same "Sign In" button position in a row can otherwise get
            # coalesced into a double-click and the second never fires (see
            # CLAUDE.md's "Known layout gotcha").
            await asyncio.sleep(0.6)
            app.screen.query_one("#maintenance_description", Input).value = "scope is loose"
            await pilot.click("#signin")
            await pilot.pause()

            weapon = _db.get_weapon_by_serial(app.conn, "MSN-1")
            assert weapon["status"] == "in_maintenance"
            assert _db.get_open_signout_for_item(app.conn, weapon["id"]) is None, \
                "weapon should no longer be signed out"
            assert weapon["id"] not in {w["id"] for w in _db.list_weapons(app.conn, status="in_arms_room")}

            records = _db.list_open_service_records(app.conn)
            assert len(records) == 1, \
                f"expected 1 open service record created from the sign-in flag, got {len(records)}"
            assert records[0]["serial_number"] == "MSN-1"
            assert records[0]["description"] == "scope is loose"
            assert maintenance_description.display is False, \
                "the description field should hide itself again after a successful sign-in"

            # It must actually show up on the Maintenance screen now.
            await pilot.click("#back")
            await pilot.pause()
            await pilot.click("#maintenance")
            await pilot.pause()
            service_table = app.screen.query_one("#service_table", DataTable)
            assert service_table.row_count == 1, \
                "the flagged weapon should appear in the Maintenance screen's service records"
            assert str(service_table.get_cell_at((0, 1))) == "M001"


def test_sign_out_locks_new_personnel_when_existing_selected():
    with _redirected_banner_path():
        asyncio.run(_run_sign_out_locks_new_personnel_when_existing_selected())


async def _run_sign_out_locks_new_personnel_when_existing_selected():
    """Regression/feature test: picking someone from the "Select personnel"
    dropdown should lock (disable) the "New Personnel..." field and clear
    any stale text in it; deselecting should unlock it again."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            await pilot.click("#weapons")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#stock_number", Input).value = "L001"
            app.screen.query_one("#serial", Input).value = "LSN-1"
            app.screen.query_one("#nomenclature", Input).value = "M4 Carbine"
            await pilot.click("#add")
            await pilot.pause()
            await pilot.click("#back")
            await pilot.pause()

            await pilot.click("#personnel")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#full_name", Input).value = "Rivera"
            await pilot.click("#add")
            await pilot.pause()
            await pilot.click("#back")
            await pilot.pause()

            await pilot.click("#signout")
            await pilot.pause()
            new_personnel = app.screen.query_one("#new_personnel", Input)
            select = app.screen.query_one("#personnel", Select)
            assert not new_personnel.disabled, "New Personnel... should start unlocked"

            new_personnel.value = "CPT Smith"
            select.value = 1
            await pilot.pause()
            assert new_personnel.disabled, \
                "picking an existing person should lock New Personnel..."
            assert new_personnel.value == "", \
                "locking should clear any stale text already typed there"

            select.clear()
            await pilot.pause()
            assert not new_personnel.disabled, \
                "deselecting should unlock New Personnel... again"

            # Regression: after an explicit .clear(), Select.value becomes
            # Select.NULL, not Select.BLANK (a different, non-equal sentinel)
            # - a naive `value == Select.BLANK` check misses this and lets a
            # NoSelection object reach db.open_signout(), crashing with
            # sqlite3.ProgrammingError instead of showing a validation error.
            app.screen.query_one("#condition_out", Input).value = "serviceable"
            await pilot.click("#signout")
            await pilot.pause()
            assert "select personnel" in str(app.screen.query_one("#error", Label).content).lower(), \
                "clearing the dropdown then signing out should show a validation error, not crash"
            assert _db.list_open_signouts(app.conn) == [], \
                "the rejected attempt should not have created a sign-out"

            # And the dropdown-selected path still works end to end. A real
            # sleep (not pilot.pause()) breaks the double-click coalescing
            # window between this and the previous "Sign Out" click at the
            # same screen position (see CLAUDE.md's "Known layout gotcha").
            await asyncio.sleep(0.6)
            select.value = 1
            app.screen.query_one("#condition_out", Input).value = "serviceable"
            await pilot.click("#signout")
            await pilot.pause()

            weapon = _db.get_weapon_by_serial(app.conn, "LSN-1")
            open_signout = _db.get_open_signout_for_item(app.conn, weapon["id"])
            assert open_signout is not None
            assert open_signout["personnel_id"] == 1


def test_mal_assignment_auto_fills_sign_out():
    with _redirected_banner_path():
        asyncio.run(_run_mal_assignment_auto_fills_sign_out())


async def _run_mal_assignment_auto_fills_sign_out():
    """MAL screen: assigning a person to a weapon there should auto-fill
    that person in Sign Out's personnel field once that weapon is selected -
    and leave it blank for a weapon with no MAL assignment."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            await pilot.click("#weapons")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#stock_number", Input).value = "M001"
            app.screen.query_one("#serial", Input).value = "MSN-1, MSN-2"
            app.screen.query_one("#nomenclature", Input).value = "M4 Carbine"
            await pilot.click("#add")
            await pilot.pause()
            await pilot.click("#back")
            await pilot.pause()

            await pilot.click("#personnel")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#full_name", Input).value = "Rivera"
            await pilot.click("#add")
            await pilot.pause()
            await pilot.click("#back")
            await pilot.pause()

            weapon1 = _db.get_weapon_by_serial(app.conn, "MSN-1")
            personnel = _db.list_personnel(app.conn, active_only=False)[0]

            # Assign MSN-1 to Rivera via the MAL screen.
            await pilot.click("#mal")
            await pilot.pause()
            mal_table = app.screen.query_one("#mal_table", DataTable)
            assert mal_table.row_count == 2, f"expected 2 weapons on the MAL screen, got {mal_table.row_count}"
            mal_table.move_cursor(row=0)
            await pilot.pause()
            await pilot.click("#assign")
            await pilot.pause()
            app.screen.query_one("#personnel", Select).value = personnel["id"]
            await pilot.click("#assign")
            await pilot.pause()
            assert str(mal_table.get_cell_at((0, 2))) == "Rivera", \
                "MAL table should show the newly assigned person"
            await pilot.click("#back")
            await pilot.pause()

            assert _db.get_weapon(app.conn, weapon1["id"])["assigned_personnel_id"] == personnel["id"]

            # Sign Out: the MAL-assigned weapon's row should auto-fill the
            # personnel Select (and lock New Personnel... as a result).
            await pilot.click("#signout")
            await pilot.pause()
            weapons_table = app.screen.query_one("#weapons_table", DataTable)
            select = app.screen.query_one("#personnel", Select)
            new_personnel = app.screen.query_one("#new_personnel", Input)
            assert str(weapons_table.get_cell_at((0, 1))) == "MSN-1", \
                "expected MSN-1 (the MAL-assigned weapon) first by serial order"
            assert select.value == personnel["id"], \
                "Sign Out should auto-fill the MAL-assigned person for the selected weapon"
            assert new_personnel.disabled, "auto-fill should lock New Personnel... same as a manual pick"

            # Moving to the unassigned weapon should clear the auto-fill.
            weapons_table.move_cursor(row=1)
            await pilot.pause()
            assert str(weapons_table.get_cell_at((1, 1))) == "MSN-2"
            assert select.is_blank(), "an unassigned weapon should leave the personnel field blank"
            assert not new_personnel.disabled, "clearing the auto-fill should unlock New Personnel... again"

            # Signing out the MAL-assigned weapon should record that person.
            weapons_table.move_cursor(row=0)
            await pilot.pause()
            app.screen.query_one("#condition_out", Input).value = "serviceable"
            await pilot.click("#signout")
            await pilot.pause()

            open_signout = _db.get_open_signout_for_item(app.conn, weapon1["id"])
            assert open_signout is not None
            assert open_signout["personnel_id"] == personnel["id"]


def test_weapons_table_sorts_by_stock_number_then_header_click():
    with _redirected_banner_path():
        asyncio.run(_run_weapons_table_sorts_by_stock_number_then_header_click())


async def _run_weapons_table_sorts_by_stock_number_then_header_click():
    """Default load order should be stock_number, falling back to
    serial_number when stock_number is blank; clicking a column header
    should then re-sort by that column, toggling ascending/descending on
    repeated clicks of the same header."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            # Created directly via db, not AddWeaponModal - the modal requires
            # a stock number, but a migrated database can have weapons with a
            # blank one (see CLAUDE.md), which is exactly the case being
            # tested here.
            _db.create_weapon(app.conn, "R006", "AAA-1", "M4 Carbine")
            _db.create_weapon(app.conn, "R005", "AAA-3", "M4 Carbine")
            _db.create_weapon(app.conn, "", "AAA-2", "M4 Carbine")

            await pilot.click("#weapons")
            await pilot.pause()
            table = app.screen.query_one("#weapons_table", DataTable)

            # Default order: blank stock number first (sorts lowest), then
            # ascending by stock number - AAA-2 ('', blank), AAA-3 (R005),
            # AAA-1 (R006).
            assert [str(table.get_cell_at((r, 1))) for r in range(3)] == ["AAA-2", "AAA-3", "AAA-1"], \
                "default order should be stock_number, falling back to serial_number when blank"

            # Click the "Serial" column header - should re-sort ascending by
            # serial instead: AAA-1, AAA-2, AAA-3.
            serial_column = table.ordered_columns[1]
            table.post_message(
                DataTable.HeaderSelected(table, serial_column.key, 1, serial_column.label)
            )
            await pilot.pause()
            assert [str(table.get_cell_at((r, 1))) for r in range(3)] == ["AAA-1", "AAA-2", "AAA-3"], \
                "clicking the Serial header should sort by serial number ascending"

            # Clicking the same header again should reverse to descending.
            table.post_message(
                DataTable.HeaderSelected(table, serial_column.key, 1, serial_column.label)
            )
            await pilot.pause()
            assert [str(table.get_cell_at((r, 1))) for r in range(3)] == ["AAA-3", "AAA-2", "AAA-1"], \
                "clicking the same header again should reverse the sort order"
            assert table.ordered_columns[1].label.plain == "Serial ▼", \
                "a header click should show the same sort marker a keyboard sort would"

            # A reload (e.g. navigating away and back) should drop the
            # header-click sort and return to the stock_number default.
            await pilot.click("#back")
            await pilot.pause()
            await pilot.click("#weapons")
            await pilot.pause()
            table = app.screen.query_one("#weapons_table", DataTable)
            assert [str(table.get_cell_at((r, 1))) for r in range(3)] == ["AAA-2", "AAA-3", "AAA-1"], \
                "reloading the screen should reset to the stock_number default order"
            assert table.ordered_columns[1].label.plain == "Serial", \
                "reloading should also clear the sort marker left over from before"


def test_weapons_table_sorts_via_keyboard_only():
    with _redirected_banner_path():
        asyncio.run(_run_weapons_table_sorts_via_keyboard_only())


async def _run_weapons_table_sorts_via_keyboard_only():
    """This is a TUI that may run on a headless box with no mouse at all -
    ']'/'[' (cycle which column is sorted) and 'r' (reverse it) must be able
    to do everything a header click can, driven here purely via pilot.press,
    no pilot.click anywhere near the table. Also checks the header label
    itself grows a '▲'/'▼' marker on whichever column is currently sorted -
    the visual indicator for "which column, which direction" that a
    keyboard-only user relies on instead of noticing where the mouse
    clicked."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            _db.create_weapon(app.conn, "R006", "AAA-1", "M4 Carbine")
            _db.create_weapon(app.conn, "R005", "AAA-3", "M4 Carbine")
            _db.create_weapon(app.conn, "", "AAA-2", "M4 Carbine")

            await pilot.click("#weapons")
            await pilot.pause()
            table = app.screen.query_one("#weapons_table", DataTable)
            # WeaponsScreen doesn't auto-focus its table (only Maintenance
            # does, for its own multi-select reasons) - a keyboard-only user
            # would Tab onto it; do the same here instead of clicking it.
            table.focus()
            await pilot.pause()

            assert [str(table.get_cell_at((r, 1))) for r in range(3)] == ["AAA-2", "AAA-3", "AAA-1"], \
                "default order should be stock_number, falling back to serial_number when blank"
            assert [c.label.plain for c in table.ordered_columns] == \
                ["Stock #", "Serial", "Nomenclature", "Status", "Optic(s)", "Notes"], \
                "no column should show a sort marker before anything is sorted"

            # ']' moves from column 0 (Stock #) to column 1 (Serial) and
            # sorts ascending by it.
            await pilot.press("]")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 1))) for r in range(3)] == ["AAA-1", "AAA-2", "AAA-3"], \
                "']' should move to the Serial column and sort ascending by it"
            assert table.ordered_columns[1].label.plain == "Serial ▲", \
                "the Serial header should show an ascending marker"
            assert table.ordered_columns[0].label.plain == "Stock #", \
                "a column that isn't sorted shouldn't show any marker"

            # 'r' reverses the current column (Serial) in place, without
            # moving to a different column.
            await pilot.press("r")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 1))) for r in range(3)] == ["AAA-3", "AAA-2", "AAA-1"], \
                "'r' should reverse the currently-sorted column"
            assert table.ordered_columns[1].label.plain == "Serial ▼", \
                "reversing should flip the Serial header's marker to descending"

            # '[' moves back - from Serial, one step back is Stock #ascending.
            await pilot.press("[")
            await pilot.pause()
            assert [str(table.get_cell_at((r, 1))) for r in range(3)] == ["AAA-2", "AAA-3", "AAA-1"], \
                "'[' should move back to the Stock # column and sort ascending by it"
            assert table.ordered_columns[0].label.plain == "Stock # ▲", \
                "the marker should move to Stock # once that's the sorted column"
            assert table.ordered_columns[1].label.plain == "Serial", \
                "Serial's marker should be gone once it's no longer the sorted column"


def test_armorer_roles_passwords_and_deactivation():
    with _redirected_banner_path():
        asyncio.run(_run_armorer_roles_passwords_and_deactivation())


async def _press(app, pilot, button_id):
    # Button.press() rather than pilot.click(): several of these hit the
    # same button position back-to-back (see CLAUDE.md's click-coalescing note).
    app.screen.query_one(f"#{button_id}").press()
    await pilot.pause()


async def _login(app, pilot, username, password):
    app.screen.query_one("#username", Input).value = username
    app.screen.query_one("#password", Input).value = password
    await _press(app, pilot, "login")


async def _run_armorer_roles_passwords_and_deactivation():
    from textual.widgets import Switch

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(120, 50)) as pilot:
            # Bootstrap account is an admin.
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "alicepass"
            app.screen.query_one("#confirm", Input).value = "alicepass"
            await _press(app, pilot, "create")
            assert app.current_user["is_admin"] == 1, "bootstrap account should be an admin"

            await _press(app, pilot, "armorers")
            assert app.screen.query_one("#admin_actions").display, "admin should see admin controls"

            # Admin adds a regular armorer.
            await _press(app, pilot, "add")
            app.screen.query_one("#username", Input).value = "bob"
            app.screen.query_one("#password", Input).value = "bobpass"
            app.screen.query_one("#confirm", Input).value = "bobpass"
            assert app.screen.query_one("#is_admin", Switch).value is False
            await _press(app, pilot, "add")
            bob = _db.get_user_by_username(app.conn, "bob")
            assert bob is not None and bob["is_admin"] == 0 and bob["active"] == 1

            # Admin can't deactivate themselves (alice sorts first -> row 0).
            table = app.screen.query_one("#users_table", DataTable)
            table.move_cursor(row=0)
            await _press(app, pilot, "toggle_active")
            assert "own account" in str(app.screen.query_one("#error", Label).render())
            assert _db.get_user_by_username(app.conn, "alice")["active"] == 1

            # Change own password: wrong current password is rejected.
            await _press(app, pilot, "change_password")
            app.screen.query_one("#current", Input).value = "wrong"
            app.screen.query_one("#password", Input).value = "alicenew"
            app.screen.query_one("#confirm", Input).value = "alicenew"
            await _press(app, pilot, "save")
            assert "incorrect" in str(app.screen.query_one("#error", Label).render())
            app.screen.query_one("#current", Input).value = "alicepass"
            await _press(app, pilot, "save")
            alice = _db.get_user_by_username(app.conn, "alice")
            from arms import auth as _auth
            assert _auth.verify_password("alicenew", alice["password_salt"], alice["password_hash"])

            # Deactivate bob (row 1), confirming the dialog.
            table.move_cursor(row=1)
            await _press(app, pilot, "toggle_active")
            await _press(app, pilot, "confirm")
            assert _db.get_user_by_username(app.conn, "bob")["active"] == 0
            assert str(table.get_cell_at((1, 2))) == "Deactivated"

            # Deactivated bob can't log in, even with the right password.
            await _press(app, pilot, "back")
            await _press(app, pilot, "logout")
            await _login(app, pilot, "bob", "bobpass")
            assert app.current_user is None
            assert "deactivated" in str(app.screen.query_one("#error", Label).render())

            # Alice reactivates bob and resets his password.
            await _login(app, pilot, "alice", "alicenew")
            await _press(app, pilot, "armorers")
            table = app.screen.query_one("#users_table", DataTable)
            table.move_cursor(row=1)
            await _press(app, pilot, "toggle_active")
            assert _db.get_user_by_username(app.conn, "bob")["active"] == 1
            await _press(app, pilot, "reset_password")
            app.screen.query_one("#password", Input).value = "bobreset"
            app.screen.query_one("#confirm", Input).value = "bobreset"
            await _press(app, pilot, "save")

            # Bob logs in with the reset password and sees no admin controls.
            await _press(app, pilot, "back")
            await _press(app, pilot, "logout")
            await _login(app, pilot, "bob", "bobreset")
            assert app.current_user["username"] == "bob"
            await _press(app, pilot, "armorers")
            assert not app.screen.query_one("#admin_actions").display, \
                "non-admins must not see admin controls"


def test_migration_promotes_oldest_user_to_admin():
    import sqlite3

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "legacy.db"
        legacy = sqlite3.connect(db_path)
        legacy.execute(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, "
            "password_hash TEXT NOT NULL, password_salt TEXT NOT NULL, "
            "created_at TEXT NOT NULL DEFAULT (datetime('now')))"
        )
        legacy.execute("INSERT INTO users (username, password_hash, password_salt) VALUES ('first', 'h', 's')")
        legacy.execute("INSERT INTO users (username, password_hash, password_salt) VALUES ('second', 'h', 's')")
        legacy.commit()
        legacy.close()

        conn = _db.connect(db_path)
        users = {u["username"]: u for u in _db.list_users(conn)}
        assert users["first"]["is_admin"] == 1 and users["second"]["is_admin"] == 0
        assert users["first"]["active"] == 1 and users["second"]["active"] == 1
        conn.close()
        # Re-connecting must not re-run the promotion or otherwise change anything.
        conn = _db.connect(db_path)
        assert [u["is_admin"] for u in _db.list_users(conn)] == [1, 0]
        conn.close()


def test_optic_edit_and_delete():
    with _redirected_banner_path():
        asyncio.run(_run_optic_edit_and_delete())


async def _run_optic_edit_and_delete():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await _press(app, pilot, "create")
            weapon_id = _db.create_weapon(app.conn, "R001", "SN-001", "M4 Carbine", "")
            _db.create_optic(app.conn, "ACOG-001", "ACOG", "")
            _db.create_optic(app.conn, "M68-001", "M68", "")
            _db.assign_optic(app.conn, _db.get_optic_by_serial(app.conn, "ACOG-001")["id"], weapon_id)

            await _press(app, pilot, "optics")
            table = app.screen.query_one("#optics_table", DataTable)
            assert table.row_count == 2
            # Default order is type, serial -> ACOG-001 first.

            # Edit: renaming to an existing serial is rejected.
            await _press(app, pilot, "edit")
            app.screen.query_one("#serial", Input).value = "M68-001"
            await _press(app, pilot, "save")
            assert "already used" in str(app.screen.query_one("#error", Label).render())
            app.screen.query_one("#serial", Input).value = "ACOG-009"
            app.screen.query_one("#optic_type", Input).value = "ACOG TA31"
            app.screen.query_one("#notes", Input).value = "re-zeroed"
            await _press(app, pilot, "save")
            edited = _db.get_optic_by_serial(app.conn, "ACOG-009")
            assert edited is not None and edited["optic_type"] == "ACOG TA31"
            assert edited["notes"] == "re-zeroed"
            assert edited["assigned_item_id"] == weapon_id, "edit should keep the assignment"
            assert _db.get_optic_by_serial(app.conn, "ACOG-001") is None

            # Delete: cancel keeps it, confirm removes it.
            await _press(app, pilot, "delete")
            await _press(app, pilot, "cancel")
            assert table.row_count == 2
            await _press(app, pilot, "delete")
            await _press(app, pilot, "confirm")
            assert table.row_count == 1
            assert _db.get_optic_by_serial(app.conn, "ACOG-009") is None
            assert _db.get_optics_for_item(app.conn, weapon_id) == []
            assert _db.get_optic_by_serial(app.conn, "M68-001") is not None


def test_filter_boxes_filter_tables_as_you_type():
    with _redirected_banner_path():
        asyncio.run(_run_filter_boxes_filter_tables_as_you_type())


async def _run_filter_boxes_filter_tables_as_you_type():
    """Every weapon/optic/personnel table has a FilterInput above it that
    narrows the rows on each keystroke (typed here via pilot.press, not by
    setting .value, so it goes through the real Input.Changed path), keeps
    the current sort, and hands focus back and forth with Enter and '/'.
    Also checks Sign Out's per-keystroke rebuild doesn't wipe a personnel
    pick made by hand for the weapon still under the cursor."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            _db.create_weapon(app.conn, "R001", "XK-100", "M4 Carbine")
            _db.create_weapon(app.conn, "R002", "XK-200", "M4 Carbine")
            _db.create_weapon(app.conn, "R003", "ZZ-300", "M249 SAW")
            _db.create_personnel(app.conn, "Rivera", "SGT", "1st PLT")
            _db.create_personnel(app.conn, "Nguyen", "SPC", "2nd PLT")

            def serials(table):
                return [str(table.get_cell_at((r, 1))) for r in range(table.row_count)]

            # Weapons: filter by serial, then by stock number, case-insensitive.
            await pilot.click("#weapons")
            await pilot.pause()
            table = app.screen.query_one("#weapons_table", DataTable)
            filter_box = app.screen.query_one(".filter", Input)
            filter_box.focus()
            await pilot.press("x", "k")
            await pilot.pause()
            assert serials(table) == ["XK-100", "XK-200"], "lowercase 'xk' should match XK- serials"

            # Sort descending by serial, then narrow further - sort must hold.
            table.focus()
            await pilot.press("]", "r")
            await pilot.pause()
            assert serials(table) == ["XK-200", "XK-100"]
            await pilot.press("/")
            await pilot.pause()
            assert app.focused is filter_box, "'/' in the table should jump to its filter box"
            await pilot.press("backspace", "backspace", "r", "0")
            await pilot.pause()
            assert serials(table) == ["ZZ-300", "XK-200", "XK-100"], \
                "'r0' matches every stock #, still sorted by serial descending"
            await pilot.press("0", "3")
            await pilot.pause()
            assert serials(table) == ["ZZ-300"], "stock number R003 only"
            await pilot.press("enter")
            await pilot.pause()
            assert app.focused is table, "Enter in the filter box should hand focus to the table"
            filter_box.value = ""
            await pilot.pause()
            assert table.row_count == 3, "clearing the filter should bring every row back"
            await pilot.click("#back")
            await pilot.pause()

            # Personnel: filter by name.
            await pilot.click("#personnel")
            await pilot.pause()
            app.screen.query_one(".filter", Input).focus()
            await pilot.press("n", "g", "u")
            await pilot.pause()
            ptable = app.screen.query_one("#personnel_table", DataTable)
            assert ptable.row_count == 1 and str(ptable.get_cell_at((0, 1))) == "Nguyen"
            await pilot.click("#back")
            await pilot.pause()

            # Sign Out: pick someone by hand for XK-200, then type a filter
            # that keeps XK-200 visible - the pick must survive each rebuild.
            await pilot.click("#signout")
            await pilot.pause()
            wtable = app.screen.query_one("#weapons_table", DataTable)
            wtable.move_cursor(row=1)
            await pilot.pause()
            assert str(wtable.get_cell_at((1, 1))) == "XK-200"
            rivera = [p for p in _db.list_personnel(app.conn) if p["full_name"] == "Rivera"][0]
            select = app.screen.query_one("#personnel", Select)
            select.value = rivera["id"]
            await pilot.pause()
            app.screen.query_one(".filter", Input).focus()
            await pilot.press("2", "0", "0")
            await pilot.pause()
            assert serials(wtable) == ["XK-200"]
            assert select.value == rivera["id"], "filtering shouldn't clobber a hand-picked person"
            app.screen.query_one("#condition_out", Input).value = "serviceable"
            await pilot.click("#signout")
            await pilot.pause()
            weapon = _db.get_weapon_by_serial(app.conn, "XK-200")
            signout = _db.get_open_signout_for_item(app.conn, weapon["id"])
            assert signout is not None and signout["personnel_id"] == rivera["id"], \
                "the filtered-to weapon should be the one signed out"
            await pilot.click("#back")
            await pilot.pause()

            # Sign In: filter by the personnel name on the sign-out.
            await pilot.click("#signin")
            await pilot.pause()
            app.screen.query_one(".filter", Input).focus()
            await pilot.press("r", "i", "v")
            await pilot.pause()
            stable = app.screen.query_one("#signouts_table", DataTable)
            assert stable.row_count == 1 and str(stable.get_cell_at((0, 2))) == "XK-200"
            await pilot.press("z")
            await pilot.pause()
            assert stable.row_count == 0, "no sign-out matches 'rivz'"
            await pilot.click("#back")
            await pilot.pause()

            # Maintenance: filter, then sending to maintenance sends the
            # visible (filtered) row, not whatever used to sit at that position.
            await pilot.click("#maintenance")
            await pilot.pause()
            mtable = app.screen.query_one("#weapons_table", DataTable)
            app.screen.query(".filter").first(Input).focus()
            await pilot.press("z", "z")
            await pilot.pause()
            assert str(mtable.get_cell_at((0, 2))) == "ZZ-300" and mtable.row_count == 1
            assert not mtable.checked, "with nothing ticked, the highlighted row is sent"
            await pilot.click("#send")
            await pilot.pause()
            app.screen.query_one("#description", Input).value = "cleaning"
            await pilot.click("#send")
            await pilot.pause()
            assert _db.get_weapon_by_serial(app.conn, "ZZ-300")["status"] == "in_maintenance"
            assert _db.get_weapon_by_serial(app.conn, "XK-100")["status"] == "in_arms_room"


def test_dashboard_arrow_key_navigation(monkeypatch):
    monkeypatch.delenv("ARMS_DEDICATED", raising=False)  # 19 buttons, so the last row is short
    with _redirected_banner_path():
        asyncio.run(_run_dashboard_arrow_key_navigation())


async def _run_dashboard_arrow_key_navigation():
    with tempfile.TemporaryDirectory() as tmp:
        app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            # First menu button is focused on arrival, no Tab needed.
            assert app.focused.id == "weapons"
            # Grid is 4 wide: right steps one, down jumps a row.
            expected = [
                ("right", "signout"),
                ("down", "mal"),
                ("down", "security_checks"),
                ("right", "inventories"),
                ("right", "documents"),
                ("right", "publications"),  # wraps onto the next row
                ("right", "compliance"),
                ("right", "armorers"),
                ("right", "branding"),
                ("down", "logout"),     # short last row: lands on its last button
                ("down", "logout"),     # already on last row: no-op
                ("left", "backups"),
                ("left", "printers"),
                ("up", "publications"),
                ("up", "weapon_cards"),
                ("up", "optics"),
                ("up", "weapons"),
                ("up", "weapons"),      # top row: no-op
                ("right", "signout"),
                ("right", "signin"),
                ("left", "signout"),
                ("left", "weapons"),
                ("left", "weapons"),    # first button: no-op
            ]
            for key, button_id in expected:
                await pilot.press(key)
                assert app.focused.id == button_id, (key, app.focused.id)

            await pilot.press("right", "enter")
            await pilot.pause()
            assert app.screen.__class__.__name__ == "SignOutScreen"


def test_sign_in_batch_select():
    with _redirected_banner_path():
        asyncio.run(_run_sign_in_batch_select())


async def _run_sign_in_batch_select():
    """Sign In uses the same multi-select as Maintenance: the
    selected weapons are all signed in with the shared form values, and
    a resort first must not send the wrong rows."""
    with tempfile.TemporaryDirectory() as tmp:
        app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            conn = app.conn
            user_id = app.current_user["id"]
            person = _db.create_personnel(conn, "Smith", "SGT", "")
            for i in range(1, 5):
                weapon_id = _db.create_weapon(conn, f"S00{i}", f"SSN-{i}", "M4 Carbine")
                _db.open_signout(conn, weapon_id, person, user_id, "2026-01-01", None, "ok", "")

            await pilot.click("#signin")
            await pilot.pause()
            table = app.screen.query_one("#signouts_table", DataTable)
            assert table.row_count == 4
            assert app.focused is table, "table should be focused so Shift+ works right away"

            def marks():
                return [str(table.get_cell_at((r, 0))) for r in range(table.row_count)]

            def serial_at(r):
                return str(table.get_cell_at((r, 2)))

            assert marks() == ["", "", "", ""]
            button = app.screen.query_one("#signin", Button)
            assert str(button.label) == "Sign In"
            await pilot.press("down", "down", "space", "down", "space")
            await pilot.pause()
            assert marks() == ["", "", "*", "*"]

            # Resort by serial descending: the ticks stay with their weapons,
            # and filtering them out of view doesn't lose them.
            await pilot.press("]", "]", "r")
            await pilot.pause()
            assert serial_at(0) == "SSN-4"
            assert marks() == ["*", "*", "", ""]
            table.set_filter("SSN-1")
            await pilot.pause()
            assert marks() == [""] and str(button.label) == "Sign In (2)"

            # Sign the two in (SSN-4, SSN-3), to maintenance.
            app.screen.query_one("#signed_in_at", Input).value = "2026-01-05"
            app.screen.query_one("#condition_in", Input).value = "dirty"
            app.screen.query_one("#send_to_maintenance").value = True
            await pilot.pause()
            app.screen.query_one("#maintenance_description", Input).value = "needs cleaning"
            await pilot.click("#signin")
            await pilot.pause()

            still_out = sorted(s["serial_number"] for s in _db.list_open_signouts(conn))
            assert still_out == ["SSN-1", "SSN-2"], still_out
            table.set_filter("")
            assert table.row_count == 2 and marks() == ["", ""]
            assert str(button.label) == "Sign In"
            for serial in ("SSN-3", "SSN-4"):
                weapon = _db.get_weapon_by_serial(conn, serial)
                assert weapon["status"] == "in_maintenance"
            records = _db.list_open_service_records(conn)
            assert sorted(r["serial_number"] for r in records) == ["SSN-3", "SSN-4"]
            assert all(r["description"] == "needs cleaning" and r["opened_at"] == "2026-01-05" for r in records)
            row = conn.execute(
                "SELECT signed_in_at, condition_in FROM signouts s JOIN weapons w ON w.id = s.item_id"
                " WHERE w.serial_number = 'SSN-3'"
            ).fetchone()
            assert tuple(row) == ("2026-01-05", "dirty")


def test_sign_out_suggests_existing_personnel():
    with _redirected_banner_path():
        asyncio.run(_run_sign_out_suggests_existing_personnel())


async def _run_sign_out_suggests_existing_personnel():
    """Typing in Sign Out's "New Personnel..." lists matching existing
    personnel; picking one selects them instead of creating a duplicate, and
    typing an exact existing rank+name also reuses that record."""
    from textual.widgets import OptionList

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            for serial in ("SG-1", "SG-2", "SG-3"):
                _db.create_weapon(app.conn, "S001", serial, "M4 Carbine")
            smith = _db.create_personnel(app.conn, "Smith", "CPT", "HQ")
            _db.create_personnel(app.conn, "Smithers", "SGT", "")
            _db.create_personnel(app.conn, "Jones", "PFC", "")

            await pilot.click("#signout")
            await pilot.pause()
            suggestions = app.screen.query_one("#personnel_suggestions", OptionList)
            new_personnel = app.screen.query_one("#new_personnel", Input)
            assert not suggestions.display, "no suggestions before typing"

            new_personnel.focus()
            await pilot.press(*"smi")
            await pilot.pause()
            assert suggestions.display
            assert suggestions.option_count == 2, "Smith and Smithers both match 'smi'"

            await pilot.press("space", *"hq")
            await pilot.pause()
            assert suggestions.option_count == 1, "'smi hq' narrows to CPT Smith (HQ)"

            await pilot.press("down", "enter")
            await pilot.pause()
            assert app.screen.query_one("#personnel", Select).value == smith
            assert new_personnel.value == "" and new_personnel.disabled
            assert not suggestions.display

            await pilot.click("#signout")
            await pilot.pause()
            assert len(_db.list_personnel(app.conn, active_only=False)) == 3, \
                "picking a suggestion must not create a new personnel record"
            weapon = _db.get_weapon_by_serial(app.conn, "SG-1")
            assert _db.get_open_signout_for_item(app.conn, weapon["id"])["personnel_id"] == smith

            # Typing an existing person's exact rank+name reuses them too.
            new_personnel.value = "cpt smith"
            new_personnel.focus()
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            assert len(_db.list_personnel(app.conn, active_only=False)) == 3, \
                "exact match should reuse the existing record"
            weapon = _db.get_weapon_by_serial(app.conn, "SG-2")
            assert _db.get_open_signout_for_item(app.conn, weapon["id"])["personnel_id"] == smith


def test_merge_personnel():
    with _redirected_banner_path():
        asyncio.run(_run_merge_personnel())


async def _run_merge_personnel():
    """Personnel's "Merge Into..." moves the selected duplicate's sign-outs
    and MAL assignment to the chosen person, fills their blank section from
    the duplicate, and deletes the duplicate."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(100, 50)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await pilot.click("#create")
            await pilot.pause()

            conn = app.conn
            keep = _db.create_personnel(conn, "Laboy", "SGT", "")
            dup = _db.create_personnel(conn, "Laboy", "SGT", "ADAMS")
            other = _db.create_personnel(conn, "Jones", "PFC", "")
            w1 = _db.create_weapon(conn, "R001", "MG-1", "M4 Carbine")
            w2 = _db.create_weapon(conn, "R002", "MG-2", "M4 Carbine")
            user_id = app.current_user["id"]
            _db.open_signout(conn, w1, dup, user_id, "2026-12-01", None, "", "")
            _db.close_signout(conn, _db.get_open_signout_for_item(conn, w1)["id"], user_id, "2026-12-02", "", "")
            _db.open_signout(conn, w2, keep, user_id, "2026-12-03", None, "", "")
            _db.assign_personnel(conn, w1, dup)

            await pilot.click("#personnel")
            await pilot.pause()
            table = app.screen.query_one("#personnel_table", DataTable)
            table.focus()
            dup_row = next(
                i for i in range(table.row_count)
                if table.coordinate_to_cell_key((i, 0))[0].value == str(dup)
            )
            table.move_cursor(row=dup_row)
            await pilot.pause()
            await pilot.click("#merge")
            await pilot.pause()

            # Merging without a target is refused.
            await pilot.click("#merge")
            await pilot.pause()
            assert _db.get_personnel(conn, dup) is not None

            select = app.screen.query_one("#merge_target", Select)
            assert {v for _, v in select._options if v is not Select.BLANK} >= {keep, other}
            assert dup not in [v for _, v in select._options], "can't merge into yourself"
            select.value = keep
            await pilot.pause()
            # Same button position as the refused click above: wait out the
            # double-click window or this press gets swallowed (see
            # CLAUDE.md's "Known layout gotcha").
            await asyncio.sleep(0.6)
            await pilot.click("#merge")
            await pilot.pause()

            assert app.screen.__class__.__name__ == "PersonnelScreen"
            assert _db.get_personnel(conn, dup) is None, "duplicate should be deleted"
            kept = _db.get_personnel(conn, keep)
            assert kept["section"] == "ADAMS", "blank section filled in from the duplicate"
            assert _db.personnel_usage(conn, keep) == (2, 1)
            assert _db.get_weapon(conn, w1)["assigned_personnel_id"] == keep
            assert table.row_count == 2


def test_inactive_personnel_table():
    with _redirected_banner_path():
        asyncio.run(_run_inactive_personnel_table())


async def _run_inactive_personnel_table():
    """Inactive people have their own table, which a button swaps to."""
    with tempfile.TemporaryDirectory() as tmp:
        app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:
            app.screen.query_one("#username", Input).value = "alice"
            app.screen.query_one("#password", Input).value = "secretpass"
            app.screen.query_one("#confirm", Input).value = "secretpass"
            await _press(app, pilot, "create")
            jones = _db.create_personnel(app.conn, "Jones", "PFC", "")
            smith = _db.create_personnel(app.conn, "Smith", "CPT", "")
            _db.set_personnel_active(app.conn, smith, False)
            weapons = [_db.create_weapon(app.conn, f"R{n}", f"SN-{n}", "M4") for n in range(3)]
            other = _db.create_personnel(app.conn, "Brown", "SGT", "")
            for weapon, person in zip(weapons, (jones, jones, other)):
                _db.assign_personnel(app.conn, weapon, person)

            def mal():
                return [_db.get_weapon(app.conn, w)["assigned_personnel_id"] for w in weapons]

            await _press(app, pilot, "personnel")
            active = app.screen.query_one("#personnel_table", DataTable)
            inactive = app.screen.query_one("#inactive_table", DataTable)
            swap = app.screen.query_one("#show_inactive", Button)
            toggle = app.screen.query_one("#toggle", Button)

            def people(table):
                return {int(key.value) for key in table.rows}

            assert active.display and not inactive.display
            assert people(active) == {jones, other} and people(inactive) == {smith}
            assert str(swap.label) == "Show Inactive (1)"
            assert str(toggle.label) == "Deactivate"

            # Deactivating someone takes them, and nobody else, off the MAL.
            active.move_cursor(row=active.get_row_index(str(jones)))
            await _press(app, pilot, "toggle")
            assert people(active) == {other} and people(inactive) == {jones, smith}
            assert mal() == [None, None, other]

            await _press(app, pilot, "show_inactive")
            assert inactive.display and not active.display
            assert [f.table_id for f in app.screen.query("FilterInput") if f.display] == ["inactive_table"]
            assert str(swap.label) == "Show Active (1)"
            assert str(toggle.label) == "Reactivate"
            assert app.screen.query_one("#back", Button).region.right <= 80

            # The buttons act on the table being shown, and its filter.
            app.screen.query("FilterInput").last(Input).value = "smith"
            await pilot.pause()
            assert people(inactive) == {smith}
            await _press(app, pilot, "toggle")
            assert _db.get_personnel(app.conn, smith)["active"] == 1
            assert _db.get_personnel(app.conn, jones)["active"] == 0

            await _press(app, pilot, "show_inactive")
            assert active.display and not inactive.display
            assert people(active) == {smith, other}


@contextlib.contextmanager
def _fake_cups(folder: Path):
    """Puts stand-in CUPS commands first on PATH. Every test that prints or
    opens the Printers screen must use this, or it could queue a job on - or
    reconfigure - a real printer. So if printing.py starts using another
    command, add it here too. State lives in `folder`: `printers` (one
    "NAME URI" per line), `default` and `paused`. `lp` stores its arguments
    and the job, or fails if `folder`/fail exists; `lpadmin` logs its
    arguments, and fails (leaving a broken queue, like the real one) for an
    address containing "unreachable"."""
    (folder / "printers").write_text(
        "Office_Laser ipp://office.local/ipp/print\nArms_Room ipp://[fe80::1]/ipp/print\n"
    )
    (folder / "default").write_text("Arms_Room")
    (folder / "paused").write_text("Office_Laser")
    scripts = {
        "lpstat": f'cd "{folder}"\ncase "$1" in\n'
        "-r) echo 'scheduler is running' ;;\n"
        "-e) cut -d' ' -f1 printers ;;\n"
        '-d) echo "system default destination: $(cat default)" ;;\n'
        '-v) while read -r n u; do echo "device for $n: $u"; done < printers ;;\n'
        '-p) while read -r n u; do if [ "$n" = "$(cat paused)" ]; then\n'
        'echo "printer $n disabled since now -"; echo "	Paused"\n'
        'else echo "printer $n is idle.  enabled since now"; fi; done < printers ;;\nesac\n',
        "lp": f'if [ -e "{folder}/fail" ]; then echo "lp: [bad] printer" >&2; exit 1; fi\n'
        f'echo "$@" > "{folder}/args"\ncat > "{folder}/job.pdf"\n',
        "lpadmin": f'cd "{folder}"\necho "$@" >> lpadmin_log\n'
        'if [ "$1" = -x ]; then grep -v "^$2 " printers > new; mv new printers; exit 0; fi\n'
        'echo "$2 $4" >> printers\n'
        'case "$4" in *unreachable*)\n'
        'echo "lpadmin: Printer drivers are deprecated and will stop working." >&2\n'
        'echo "lpadmin: Unable to connect to [unreachable]" >&2; exit 1 ;; esac\n',
        "lpoptions": f'printf %s "$2" > "{folder}/default"\n',
        "cupsenable": f': > "{folder}/paused"\n',
        "lpinfo": 'if [ "$1" = -m ]; then\n'
        'echo "everywhere IPP Everywhere"; echo "acme/1.ppd Acme Laser 100"\n'
        'echo "acme/2.ppd Acme Laser 200"; echo "other.ppd Other Jet"; exit; fi\n'
        "printf 'Device: uri = ipp\\n\\tclass = network\\n\\tmake-and-model = Unknown\\n'\n"
        "printf 'Device: uri = usb://Acme/Laser?serial=1\\n\\tclass = direct\\n'\n"
        "printf '\\tmake-and-model = Acme Laser [USB]\\n'\n",
    }
    for name, body in scripts.items():
        (folder / name).write_text("#!/bin/sh\n" + body)
        (folder / name).chmod(0o755)
    old_path = os.environ["PATH"]
    os.environ["PATH"] = f"{folder}{os.pathsep}{old_path}"
    try:
        yield
    finally:
        os.environ["PATH"] = old_path


def test_print_mal():
    with _redirected_banner_path(), tempfile.TemporaryDirectory() as cups:
        with _fake_cups(Path(cups)):
            asyncio.run(_run_print_mal(Path(cups)))


async def _run_print_mal(cups: Path):
    """Save the MAL as a PDF and print it, on an 80x24 terminal. Checks the
    printed order: grouped by weapon name, then by stock number, with digits compared as
    numbers (M4 before M17, R2 before R10)."""
    with tempfile.TemporaryDirectory() as tmp:
        app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
        conn = app.conn
        _db.create_weapon(conn, "R10", "SN-TEN", "M4 Carbine")
        _db.create_weapon(conn, "R2", "SN-TWO", "M4 Carbine")
        _db.create_weapon(conn, "R1", "SN-NINER", "M17 Pistol")
        person = _db.create_personnel(conn, "Muñoz", "SGT", "HQ")
        optic = _db.create_optic(conn, "ACOG-77", "ACOG (4x)")
        weapon = _db.get_weapon_by_serial(conn, "SN-TWO")
        _db.assign_personnel(conn, weapon["id"], person)
        _db.assign_optic(conn, optic, weapon["id"])

        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user_by_username(conn, _add_user(conn)))
            await pilot.pause()
            await _press(app, pilot, "mal")
            mal_screen = app.screen

            # Save as PDF: ".pdf" is added, and an existing file is kept.
            target = Path(tmp) / "mal.pdf"
            target.write_bytes(b"old")
            await _press(app, pilot, "print_mal")
            for button in app.screen.query(Button):
                assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"
            app.screen.query_one("#pdf_path", Input).value = str(Path(tmp) / "mal")
            await _press(app, pilot, "save_pdf")
            assert "already exists" in str(app.screen.query_one("#print_error", Label).render())
            assert target.read_bytes() == b"old"
            app.screen.query_one("#pdf_path", Input).value = str(Path(tmp) / "mal2")
            await _press(app, pilot, "save_pdf")
            assert app.screen is mal_screen, "saving should close the dialog"
            data = (Path(tmp) / "mal2.pdf").read_bytes()
            assert data.startswith(b"%PDF-")

            expected = [
                b"(M4 Carbine \\(2\\))", b"(R2)", b"(SN-TWO)", b"(ACOG \\(4x\\))", b"(ACOG-77)",
                b"(SGT Mu\xf1oz \\(HQ\\))", b"(R10)", b"(SN-TEN)",
                b"(M17 Pistol \\(1\\))", b"(SN-NINER)", b"(Page 1 of 1)",
            ]  # fmt: skip
            positions = [data.find(text) for text in expected]
            assert -1 not in positions, f"missing from the PDF: {expected[positions.index(-1)]}"
            assert positions == sorted(positions), "PDF rows are out of order"

            # Print: the CUPS default is preselected; a failure is shown as is.
            await _press(app, pilot, "print_mal")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert app.screen.query_one("#printer", Select).value == "Arms_Room"
            (cups / "fail").touch()
            await _press(app, pilot, "print")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert "lp: [bad] printer" in str(app.screen.query_one("#print_error", Label).render())
            (cups / "fail").unlink()
            await _press(app, pilot, "print")
            for _ in range(100):
                if app.screen is mal_screen:
                    break
                await asyncio.sleep(0.05)
            assert app.screen is mal_screen, "printing should close the dialog"
            assert (cups / "args").read_text() == "-d Arms_Room -t Master Authorization List -o sides=one-sided\n"
            assert (cups / "job.pdf").read_bytes() == data

            # Double-sided, which the dialog remembers.
            from textual.widgets import Switch

            await _press(app, pilot, "print_mal")
            await app.workers.wait_for_complete()
            switch = app.screen.query_one("#double_sided", Switch)
            assert switch.value is False
            switch.focus()
            await pilot.press("space")
            await _press(app, pilot, "print")
            for _ in range(100):
                if app.screen is mal_screen:
                    break
                await asyncio.sleep(0.05)
            assert (cups / "args").read_text().endswith(" -o sides=two-sided-long-edge\n")
            assert (cups / "job.pdf").read_bytes() == data, "the PDF is the same either way"
            await _press(app, pilot, "print_mal")
            assert app.screen.query_one("#double_sided", Switch).value is True
            for button in app.screen.query(Button):
                assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"


def test_card_log(tmp_path):
    """Print blank weapons card logs from the Personnel screen, on an 80x24 terminal."""
    from arms import card_log

    cups = tmp_path / "cups"
    cups.mkdir()

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            await _press(app, pilot, "personnel")
            screen = app.screen
            await _press(app, pilot, "card_log")
            await app.workers.wait_for_complete()
            await pilot.pause()
            for button in app.screen.query(Button):
                assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"
            app.screen.query_one("#copies", Input).value = "0"
            await _press(app, pilot, "print")
            assert "how many copies" in str(app.screen.query_one("#print_error", Label).render())
            app.screen.query_one("#copies", Input).value = "3"
            await _press(app, pilot, "print")
            for _ in range(100):
                if app.screen is screen:
                    break
                await asyncio.sleep(0.05)
            assert app.screen is screen, "printing should close the dialog"
            args = (cups / "args").read_text()
            assert "-n 3" in args and "sides=one-sided" in args
            data = (cups / "job.pdf").read_bytes()
            assert data == card_log.build_pdf()
            for title in (b"Stock #", b"Serial", b"Optic Serial", b"Name", b"Signature", b"Date Signed", b"Turn-In"):
                assert b"(" + title + b")" in data

    with _redirected_banner_path(), _fake_cups(cups):
        asyncio.run(run())


def test_moves_cards_recorded_on_weapons(tmp_path):
    """1.10.0 kept the one card a weapon could have out on the weapon."""
    path = tmp_path / "arms_test.db"
    old = _db.connect(path)
    jones, smith = _db.create_personnel(old, "Jones"), _db.create_personnel(old, "Smith")
    ids = [_db.create_weapon(old, f"R{n}", f"SN-{n}", "M4") for n in range(3)]
    old.execute("DROP TABLE weapon_cards")
    old.execute("ALTER TABLE weapons ADD COLUMN card_personnel_id INTEGER REFERENCES personnel(id)")
    old.execute("ALTER TABLE weapons ADD COLUMN card_issued_at TEXT")
    for weapon, person in ((ids[0], jones), (ids[2], smith)):
        old.execute(
            "UPDATE weapons SET card_personnel_id = ?, card_issued_at = '2026-12-01' WHERE id = ?", (person, weapon)
        )
    old.commit()
    old.close()

    for _ in range(2):  # the second time, there's nothing left to move
        conn = _db.connect(path)
        cards = [tuple(c)[:3] for c in _db.list_weapon_cards(conn)]
        assert cards == [(ids[0], jones, "2026-12-01"), (ids[2], smith, "2026-12-01")]
        conn.close()
    conn = _db.connect(path)
    _db.turn_in_weapon_card(conn, ids[0], jones)
    conn.close()
    conn = _db.connect(path)
    assert [c["personnel_id"] for c in _db.list_weapon_cards(conn)] == [smith], "must not come back"
    _db.merge_personnel(conn, smith, jones)  # the old column would block this
    assert [c["personnel_id"] for c in _db.list_weapon_cards(conn)] == [jones]
    conn.close()


def test_issue_weapons_cards():
    with _redirected_banner_path():
        asyncio.run(_run_issue_weapons_cards())


async def _run_issue_weapons_cards():
    """Issue and turn in weapons cards on the Personnel screen, on an 80x24
    terminal. Several people can have one for the same weapon."""
    from arms.mal_report import build_mal_pdf

    with tempfile.TemporaryDirectory() as tmp:
        app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
        conn = app.conn
        jones = _db.create_personnel(conn, "Jones", "PFC", "")
        smith = _db.create_personnel(conn, "Smith", "SGT", "HQ")
        r1, r2, r3, r4 = ids = [_db.create_weapon(conn, f"R{n}", f"SN-{n}", "M4 Carbine") for n in range(1, 5)]
        _db.assign_personnel(conn, r2, jones)
        _db.assign_personnel(conn, r3, smith)

        def cards():
            return {(c["weapon_id"], c["personnel_id"]): c["issued_at"] for c in _db.list_weapon_cards(conn)}

        async with app.run_test(size=(80, 24), notifications=True) as pilot:
            app.login(_db.get_user_by_username(conn, _add_user(conn)))
            await pilot.pause()
            await _press(app, pilot, "personnel")
            screen = app.screen
            table = screen.query_one("#personnel_table", DataTable)

            def select(person):
                table.move_cursor(row=table.get_row_index(str(person)))

            def held(person):
                return table.get_row(str(person))[4]

            def toasts():
                return " ".join(n.message for n in app._notifications)

            def error():
                return str(app.screen.query_one("#error", Label).render())

            def all_on_screen():
                for button in app.screen.query(Button):
                    assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"

            for button in screen.query(Button):
                assert button.region.right <= 76, f"{button.id} runs off the panel"

            # The assigned weapon is filled in. The date can be back-dated.
            select(smith)
            await _press(app, pilot, "issue_card")
            all_on_screen()
            weapon = app.screen.query_one("#card_weapon", Select)
            assert weapon.value == r3 and error() == ""
            app.screen.query_one("#issued_at", Input).value = "yesterday"
            await _press(app, pilot, "issue")
            assert "YYYY-MM-DD" in error() and cards() == {}
            app.screen.query_one("#issued_at", Input).value = "2026-12-01"
            await _press(app, pilot, "issue")
            assert app.screen is screen and cards() == {(r3, smith): "2026-12-01"}
            assert held(smith) == "R3" and held(jones) == ""
            assert "Card for R3 / SN-3 issued to SGT Smith (HQ)." in toasts()
            assert table.get_row_at(table.cursor_row)[1] == "Smith", "the cursor stays"

            # They have that one, so nothing is filled in, or offered twice.
            await _press(app, pilot, "issue_card")
            all_on_screen()
            weapon = app.screen.query_one("#card_weapon", Select)
            assert weapon.is_blank() and r3 not in [v for _, v in weapon._options]
            await _press(app, pilot, "issue")
            assert error() == "Select a weapon."

            # Assigned to someone else: a warning, that can be backed out of.
            weapon.value = r2
            await pilot.pause()
            assert error() == "Assigned to PFC Jones."
            dialog = app.screen
            await _press(app, pilot, "issue")
            assert app.screen is not dialog and len(cards()) == 1
            all_on_screen()
            await _press(app, pilot, "cancel")
            assert app.screen is dialog and len(cards()) == 1
            await _press(app, pilot, "issue")
            await _press(app, pilot, "confirm")
            assert app.screen is screen and cards()[(r2, smith)] == _db.now_str()
            assert held(smith) == "R2, R3"

            # An unassigned weapon needs no warning, however many cards are out.
            for person in (jones, smith):
                select(person)
                await _press(app, pilot, "issue_card")
                app.screen.query_one("#card_weapon", Select).value = r4
                await pilot.pause()
                assert error() == ""
                await _press(app, pilot, "issue")
                assert app.screen is screen
            assert {(r4, jones), (r4, smith)} <= set(cards())

            # Assigned after the dialog was opened: still a warning.
            select(jones)
            await _press(app, pilot, "issue_card")
            assert app.screen.query_one("#card_weapon", Select).value == r2
            app.screen.query_one("#card_weapon", Select).value = r1
            await pilot.pause()
            _db.assign_personnel(conn, r1, smith)
            dialog = app.screen
            await _press(app, pilot, "issue")
            assert app.screen is not dialog
            await _press(app, pilot, "cancel")
            await _press(app, pilot, "cancel")
            _db.unassign_personnel(conn, r1)
            assert app.screen is screen and (r1, jones) not in cards()

            # The filter finds who has a card for a weapon.
            screen.query("FilterInput").first(Input).value = "sn-3"
            await pilot.pause()
            assert [key.value for key in table.rows] == [str(smith)]
            screen.query("FilterInput").first(Input).value = ""
            await pilot.pause()

            # The MAL shows them all, but not when printed.
            await _press(app, pilot, "back")
            await _press(app, pilot, "mal")
            mal = app.screen.query_one("#mal_table", DataTable)
            today = _db.now_str()
            assert [mal.get_row(str(w))[3] for w in ids] == [
                "",
                f"Not issued; {today} to SGT Smith (HQ)",
                "2026-12-01",
                f"{today} to PFC Jones; {today} to SGT Smith (HQ)",
            ]
            for button in app.screen.query(Button):
                assert button.region.right <= 76, f"{button.id} runs off the panel"
            pdf = build_mal_pdf(conn)
            assert b"(Assigned To)" in pdf and b"Card" not in pdf and b"2026-12-01" not in pdf

            # Reassigned: the card stays with whoever has it.
            mal.move_cursor(row=mal.get_row_index(str(r3)))
            await _press(app, pilot, "assign")
            app.screen.query_one("#personnel", Select).value = jones
            await _press(app, pilot, "assign")
            assert "SGT Smith (HQ) still has a weapons card for R3 / SN-3." in toasts()
            assert mal.get_row(str(r3))[3] == "Not issued; 2026-12-01 to SGT Smith (HQ)"
            assert mal.cursor_row == 2

            # A weapon can't be deleted while a card is out for it.
            await _press(app, pilot, "back")
            await _press(app, pilot, "weapons")
            weapons = app.screen.query_one("#weapons_table", DataTable)
            weapons.move_cursor(row=weapons.get_row_index(str(r4)))
            await _press(app, pilot, "delete")
            assert "turn in its weapons cards first" in error()

            # Turn in: just the highlighted one, or several.
            await _press(app, pilot, "back")
            await _press(app, pilot, "personnel")
            screen = app.screen
            table = screen.query_one("#personnel_table", DataTable)
            select(smith)
            await _press(app, pilot, "turn_in_card")
            all_on_screen()
            assert [app.screen.query_one("#cards_table", DataTable).get_row(str(w))[3] for w in (r2, r3, r4)] == [
                today, "2026-12-01", today
            ]  # fmt: skip
            await _press(app, pilot, "cancel")
            assert len(cards()) == 4
            await _press(app, pilot, "turn_in_card")
            await _press(app, pilot, "turn_in")
            assert set(cards()) == {(r3, smith), (r4, smith), (r4, jones)}
            await _press(app, pilot, "turn_in_card")
            await pilot.press("ctrl+a")
            await pilot.pause()
            assert str(app.screen.query_one("#turn_in", Button).label) == "Turn In (2)"
            await _press(app, pilot, "turn_in")
            assert set(cards()) == {(r4, jones)} and "Turned in: R3 / SN-3, R4 / SN-4." in toasts()
            await _press(app, pilot, "turn_in_card")
            assert app.screen is screen and "SGT Smith (HQ) has no weapons card." in toasts()

            # Changed by another account since.
            for change in (
                lambda: _db.issue_weapon_card(conn, r4, jones, "2026-12-02"),
                lambda: _db.issue_weapon_card(conn, 999, jones, "2026-12-02"),
                lambda: _db.turn_in_weapon_card(conn, r4, smith),
            ):
                with pytest.raises(_db.OutdatedError):
                    change()

            # Nobody is deactivated, or taken off the MAL, while they have a card.
            select(jones)
            await _press(app, pilot, "toggle")
            assert "PFC Jones still has 1 weapons card. Turn in" in toasts()
            assert _db.get_personnel(conn, jones)["active"] == 1
            assert _db.get_weapon(conn, r2)["assigned_personnel_id"] == jones
            _db.turn_in_weapon_card(conn, r4, jones)
            await _press(app, pilot, "toggle")
            assert _db.get_personnel(conn, jones)["active"] == 0
            with pytest.raises(_db.OutdatedError):
                _db.issue_weapon_card(conn, r4, jones, "2026-12-02")

            # In 1.10.0 it was allowed. Those people can only turn cards in.
            _db.set_personnel_active(conn, jones, True)
            _db.issue_weapon_card(conn, r4, jones, "2026-12-02")
            _db.issue_weapon_card(conn, r1, jones, "2026-12-04")
            conn.execute("UPDATE personnel SET active = 0 WHERE id = ?", (jones,))
            conn.commit()
            await _press(app, pilot, "show_inactive")
            assert screen.query_one("#issue_card", Button).disabled
            assert screen.query_one("#inactive_table", DataTable).get_row(str(jones))[4] == "R1, R4"

            # Merging moves cards; if both have one for a weapon, one is left.
            _db.issue_weapon_card(conn, r4, smith, "2026-12-03")
            _db.merge_personnel(conn, jones, smith)
            assert cards() == {(r4, smith): "2026-12-03", (r1, smith): "2026-12-04"}


def test_printers_screen():
    with _redirected_banner_path(), tempfile.TemporaryDirectory() as cups:
        with _fake_cups(Path(cups)):
            asyncio.run(_run_printers_screen(Path(cups)))


async def _run_printers_screen(cups: Path):
    """Add, default, test, resume and remove printers, on an 80x24 terminal."""

    async def settle():
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

    async def press(button_id):
        await _press(app, pilot, button_id)
        await settle()

    def rows():
        table = screen.query_one("#printers_table", DataTable)
        return [table.get_row_at(i) for i in range(table.row_count)]

    def error():
        return str(app.screen.query_one("#print_error", Label).render())

    def select_row(name):
        table = screen.query_one("#printers_table", DataTable)
        table.move_cursor(row=table.get_row_index(name))

    with tempfile.TemporaryDirectory() as tmp:
        app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            await press("printers")
            screen = app.screen
            assert [row[:3] for row in rows()] == [
                ["Office_Laser", "", "Paused"], ["Arms_Room", "Yes", "Ready"],
            ]  # fmt: skip
            table = screen.query_one("#printers_table", DataTable)
            assert "[fe80::1]" in str(table._get_row_renderables(1).cells[3])

            # The selected printer is resumed, made default, then tested.
            await press("resume")
            assert rows()[0][2] == "Ready"
            await press("resume")
            assert "isn't paused" in error()
            await press("set_default")
            assert [row[1] for row in rows()] == ["Yes", ""]
            await press("test_page")
            assert (cups / "args").read_text().startswith("-d Office_Laser ")
            assert (cups / "job.pdf").read_bytes().startswith(b"%PDF-")

            # Add: everything fits, and bad input never reaches lpadmin.
            await press("add")
            for button in app.screen.query(Button):
                assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"
            address = app.screen.query_one("#address", Input)
            name = app.screen.query_one("#name", Input)
            driver = app.screen.query_one("#driver", Input)
            await press("add")
            assert "address" in error()
            address.value = "10.0.0.5"
            for bad, message in (
                ("", "Enter a name"), ("-x", "Use only"), ("two words", "Use only"),
                ("arms_room", "already a printer"),
            ):  # fmt: skip
                name.value = bad
                await press("add")
                assert message in error(), (bad, error())
            assert not (cups / "lpadmin_log").exists()

            # Long messages wrap rather than being cut off, with the buttons still visible.
            label = app.screen.query_one("#print_error", Label)
            label.update("word " * 28)
            await settle()
            assert label.region.height == 3
            for button in app.screen.query(Button):
                assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"

            # A failed add shows the real reason and leaves no queue behind.
            name.value = "Broken"
            address.value = "unreachable"
            await press("add")
            assert error() == "lpadmin: Unable to connect to [unreachable]"
            assert "Broken" not in (cups / "printers").read_text()

            # A found USB printer fills in the address, and needs a driver.
            device = app.screen.query_one("#device", Select)
            device.value = "usb://Acme/Laser?serial=1"
            await settle()
            assert address.value == "usb://Acme/Laser?serial=1"
            name.value = "USB_Laser"
            await press("add")
            assert "needs a driver" in error()
            driver.focus()
            await pilot.press(*"laser")
            await settle()
            await press("add")
            assert "Pick a driver" in error()
            driver.focus()
            await pilot.press("down", "down", "enter")
            await settle()
            assert driver.value == "Acme Laser 200"
            assert app.focused is driver
            (cups / "lpadmin_log").unlink()
            await press("add")
            assert app.screen is screen, "adding should close the dialog"
            assert (cups / "lpadmin_log").read_text() == (
                "-p USB_Laser -v usb://Acme/Laser?serial=1 -m acme/2.ppd "
                "-o printer-error-policy=retry-job -E\n"
            )
            assert [row[0] for row in rows()] == ["Office_Laser", "Arms_Room", "USB_Laser"]

            # A plain IP address is set up without a driver.
            await press("add")
            app.screen.query_one("#address", Input).value = "10.0.0.5"
            app.screen.query_one("#name", Input).value = "Network"
            await press("add")
            assert "-v ipp://10.0.0.5/ipp/print -m everywhere" in (cups / "lpadmin_log").read_text()

            # Remove asks first.
            select_row("USB_Laser")
            await press("remove")
            await press("cancel")
            assert len(rows()) == 4
            await press("remove")
            await press("confirm")
            assert [row[0] for row in rows()] == ["Office_Laser", "Arms_Room", "Network"]


def _add_user(conn) -> str:
    salt, password_hash = _auth.hash_password("secretpass")
    _db.create_user(conn, "alice", password_hash, salt, is_admin=True)
    return "alice"


def test_overdue_signouts():
    with _redirected_banner_path():
        asyncio.run(_run_overdue_signouts())


async def _run_overdue_signouts():
    """The expected return must be a date, and late sign-outs show up on the
    Dashboard and Sign In screens."""
    from datetime import date, timedelta

    today = date.today()
    yesterday = (today - timedelta(days=1)).isoformat()
    with tempfile.TemporaryDirectory() as tmp:
        app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
        conn = app.conn
        for n in range(1, 5):
            _db.create_weapon(conn, f"R{n}", f"SN-{n}", "M4 Carbine")
        person = _db.create_personnel(conn, "Smith", "SGT", "")
        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user_by_username(conn, _add_user(conn)))
            user_id = app.current_user["id"]
            await pilot.pause()
            dashboard = app.screen
            summary = dashboard.query_one("#summary", Static)
            assert "Overdue" not in str(summary.render())

            # Bad dates are refused, without creating the typed person.
            await _press(app, pilot, "signout")
            due = app.screen.query_one("#expected_return", Input)
            for text, message in (("friday", "must be a date"), (yesterday, "before the sign-out")):
                app.screen.query_one("#new_personnel", Input).value = "CPT Jones"
                due.value = text
                await _press(app, pilot, "signout")
                assert message in str(app.screen.query_one("#error", Label).render())
            assert len(_db.list_personnel(conn)) == 1
            assert not _db.list_open_signouts(conn)
            due.value = f"{today.year}-{today.month}-{today.day}"  # no leading zeros
            await _press(app, pilot, "signout")
            assert _db.list_open_signouts(conn)[0]["expected_return_at"] == today.isoformat()
            await _press(app, pilot, "back")

            # Only R2 is late: R1 is due today, R3 has older free text, R4 no date.
            for serial, expected in (("SN-2", yesterday), ("SN-3", "[b]Friday"), ("SN-4", None)):
                weapon = _db.get_weapon_by_serial(conn, serial)
                _db.open_signout(conn, weapon["id"], person, user_id, "2026-01-01", expected, "", "")
            dashboard._refresh_summary()
            await pilot.pause()
            assert "Overdue sign-outs: 1" in str(summary.render())
            for button in dashboard.query(Button):
                assert dashboard.query_one(".panel").content_region.contains_region(button.region)

            await _press(app, pilot, "signin")
            table = app.screen.query_one("#signouts_table", DataTable)
            cells = [str(c) for c in table._get_row_renderables(2).cells]
            assert "[b]Friday" in cells
            assert [table.get_row_at(i)[3] for i in (0, 1, 3)] == [
                today.isoformat(), f"{yesterday} OVERDUE", "",
            ]  # fmt: skip
            table.set_filter("overdue")
            assert [table.get_row_at(i)[2] for i in range(table.row_count)] == ["SN-2"]


def test_backups():
    with _redirected_banner_path():
        asyncio.run(_run_backups())


async def _run_backups():
    import sqlite3
    from datetime import date

    from arms import backup

    def serials(path):
        conn = sqlite3.connect(path)
        try:
            return [row[0] for row in conn.execute("SELECT serial_number FROM weapons")]
        finally:
            conn.close()

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        folder = Path(tmp) / "backups"
        today = folder / f"arms-auto-{date.today()}.db"

        # An older database is copied before connect() upgrades it.
        old = sqlite3.connect(db_path)
        old.execute(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, serial_number TEXT, nomenclature TEXT, "
            "status TEXT NOT NULL DEFAULT 'in_arms_room', notes TEXT, created_at TEXT)"
        )
        old.commit()
        old.close()
        app = ArmsApp(db_path=db_path)
        copy = sqlite3.connect(today)
        assert [r[0] for r in copy.execute("SELECT name FROM sqlite_master")] == ["items"]
        copy.close()
        assert today.stat().st_mode & 0o077 == 0, "backups should be private to their owner"

        # Old automatic backups are pruned; manual ones and other files aren't.
        today.unlink()
        for day in range(1, 21):
            (folder / f"arms-auto-2020-01-{day:02}.db").write_bytes(b"x")
        manual = folder / "arms-2020-01-01-120000.db"
        manual.write_bytes(b"x")
        _db.create_weapon(app.conn, "R1", "SN-1", "M4 Carbine")
        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            assert serials(today) == ["SN-1"], "login should make the missing backup"
            automatic = sorted(p.name for p in folder.glob("arms-auto-*"))
            assert len(automatic) == backup.AUTO_KEEP
            assert automatic[0] == "arms-auto-2020-01-08.db" and automatic[-1] == today.name
            assert manual.exists()

            # Manual backups: twice in a row keeps both; a missing folder is refused.
            await _press(app, pilot, "backups")
            table = app.screen.query_one("#backups_table", DataTable)
            before = table.row_count
            await _press(app, pilot, "backup_now")
            await _press(app, pilot, "backup_now")
            assert table.row_count == before + 2
            missing = Path(tmp) / "usb"
            app.screen.query_one("#folder", Input).value = str(missing)
            await _press(app, pilot, "backup_now")
            assert "is it mounted" in str(app.screen.query_one("#backup_error", Label).render())
            assert not missing.exists()
            missing.mkdir()
            await _press(app, pilot, "backup_now")
            assert [serials(p) for p in missing.iterdir()] == [["SN-1"]]
            assert not list(folder.glob(".arms-backup-*")), "temporary files left behind"

            # A failed automatic backup warns but doesn't block logging in.
            for path in folder.iterdir():
                path.unlink()
            folder.rmdir()
            folder.write_text("in the way")
            app.login(_db.get_user_by_username(app.conn, "alice"))
            await pilot.pause()
            assert type(app.screen).__name__ == "DashboardScreen"
            assert any("Could not back up" in n.message for n in app._notifications)


def test_hand_receipts():
    with _redirected_banner_path(), tempfile.TemporaryDirectory() as cups:
        with _fake_cups(Path(cups)):
            asyncio.run(_run_hand_receipts(Path(cups)))


async def _run_hand_receipts(cups: Path):
    """Batch DA 2062s, one per ticked weapon, on an 80x24 terminal."""
    from textual.widgets import Switch

    with tempfile.TemporaryDirectory() as tmp:
        app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
        conn = app.conn

        def error():
            return str(app.screen.query_one("#error", Label).render())

        async def add_item(description, quantity, unit="EA"):
            await _press(app, pilot, "add_item")
            app.screen.query_one("#description", Input).value = description
            app.screen.query_one("#quantity", Input).value = quantity
            app.screen.query_one("#unit", Input).value = unit
            await _press(app, pilot, "save")

        def order(data, *expected):
            position = 0
            for text in expected:
                position = data.find(text, position)
                assert position != -1, f"missing or out of order: {text}"
                position += len(text)

        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user_by_username(conn, _add_user(conn)))
            for stock, name in (("R10", "M4 Carbine"), ("R2", "m4  carbine"), ("P1", "M17 Pistol")):
                _db.create_weapon(conn, stock, f"SN-{stock}", name)
            person = _db.create_personnel(conn, "Smith", "SGT", "HQ")
            rifle = _db.get_weapon_by_serial(conn, "SN-R2")["id"]
            _db.assign_personnel(conn, rifle, person)
            _db.assign_optic(conn, _db.create_optic(conn, "ACOG-1", "ACOG (4x)"), rifle)
            await pilot.pause()
            for button in app.screen.query(Button):
                assert app.screen.query_one(".panel").content_region.contains_region(button.region)

            await _press(app, pilot, "hand_receipts")
            screen = app.screen
            table = screen.query_one("#receipt_weapons", DataTable)
            extras = screen.query_one("#extra_items", DataTable)
            await _press(app, pilot, "print_receipts")
            assert "at least one weapon" in error()
            # Who each weapon is assigned to on the MAL, also filterable.
            assert [table.get_row_at(i)[4] for i in range(3)] == ["", "", "SGT Smith (HQ)"]
            table.set_filter("smith")
            assert [table.get_row_at(i)[1] for i in range(table.row_count)] == ["R2"]
            table.set_filter("")
            table.move_cursor(row=0)

            # Ticks: Space toggles and stays while moving, filtering and
            # sorting; a filter limits Select All but keeps hidden ticks.
            assert app.focused is table
            await pilot.press("space", "down", "space", "space")
            assert table.checked == {table._row_key(0)} and table.get_row_at(0)[0] == "*"
            table.set_filter("r2")
            await _press(app, pilot, "select_all")
            table.set_filter("")
            await pilot.press("]")
            ticked = {table.get_row_at(i)[1] for i in range(3) if table.get_row_at(i)[0]}
            assert ticked == {"P1", "R2"}
            assert "Selected: 2" in str(screen.query_one("#summary", Static).render())
            await _press(app, pilot, "select_none")
            screen.query_one(".panel").scroll_home(animate=False)
            await pilot.pause()
            await pilot.click("#receipt_weapons", offset=(12, 2))
            assert table.checked == {table._row_key(1)}, "one click should tick a row"
            await _press(app, pilot, "select_all")

            # Additional items, with a quantity and unit each.
            await _press(app, pilot, "edit_item")
            assert "no additional item" in error()
            await add_item("Sling", "")
            await add_item("Bipod", "1")
            await add_item("Magazine [30 rd]", "lots")
            assert "whole number" in error()
            app.screen.query_one("#quantity", Input).value = "7"
            app.screen.query_one("#unit", Input).value = "se"
            await _press(app, pilot, "save")
            assert [extras.get_row_at(i)[0] for i in range(3)] == ["*"] * 3
            assert "Magazine [30 rd]" in str(extras._get_row_renderables(2).cells[1])
            extras.focus()
            extras.move_cursor(row=1)
            await pilot.press("space")  # no bipod
            await pilot.pause()
            assert [row["included"] for row in _db.list_receipt_items(conn)] == [1, 0, 1]

            # Material numbers are per type, ignoring case and spacing.
            await _press(app, pilot, "material_numbers")
            app.screen.query_one("#item_type", Select).value = _db.list_item_types(conn)[2]
            await pilot.pause()
            app.screen.query_one("#material_number", Input).value = "1005-01-231-0973"
            await _press(app, pilot, "save")
            assert _db.get_material_numbers(conn) == {"m4 carbine": "1005-01-231-0973"}
            await _press(app, pilot, "done")

            screen.query_one("#issued_from", Input).value = "HHC Arms Room"
            await _press(app, pilot, "print_receipts")
            await app.workers.wait_for_complete()
            await pilot.pause()
            for button in app.screen.query(Button):
                assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"
            app.screen.query_one("#pdf_path", Input).value = str(Path(tmp) / "forms")
            await _press(app, pilot, "save_pdf")
            data = (Path(tmp) / "forms.pdf").read_bytes()
            assert data.count(b"/Type /Page ") == 3, "one form per weapon"
            assert data.count(b"Smith") == 1, "only the assigned weapon's form has a TO"
            assert b"Bipod" not in data
            assert data.count(b"1005-01-231-0973") == 2
            # Cells are drawn per row: item no., UI and QTY AUTH come last.
            sling = (b"(Sling)", b"(EA)", b"(1)", b"(Magazine [30 rd])", b"(SE)", b"(7)")
            order(
                data,
                b"(HHC Arms Room)", b"(M17 Pistol, SN: SN-P1, Stock #: P1)", b"(1)", b"(EA)", b"(1)", *sling,
                b"(SGT Smith \\(HQ\\))", b"(m4 carbine, SN: SN-R2, Stock #: R2)", b"(1)", b"(EA)", b"(1)",
                b"(ACOG \\(4x\\), SN: ACOG-1)", b"(2)", b"(EA)", b"(1)", *sling,
                b"(M4 Carbine, SN: SN-R10, Stock #: R10)", *sling,
            )  # fmt: skip

            # Printing is one-sided, so forms never share a sheet.
            await _press(app, pilot, "print_receipts")
            await app.workers.wait_for_complete()
            await _press(app, pilot, "print")
            for _ in range(100):
                if app.screen is screen:
                    break
                await asyncio.sleep(0.05)
            assert (cups / "args").read_text() == "-d Arms_Room -t DA Form 2062 -o sides=one-sided\n"
            assert (cups / "job.pdf").read_bytes() == data

            # With the switch off, TO is left blank.
            assert screen.query_one("#fill_to", Switch).value is True
            screen.query_one("#fill_to", Switch).focus()
            await pilot.press("space")
            await _press(app, pilot, "print_receipts")
            await app.workers.wait_for_complete()
            app.screen.query_one("#pdf_path", Input).value = str(Path(tmp) / "blank_to")
            await _press(app, pilot, "save_pdf")
            data = (Path(tmp) / "blank_to.pdf").read_bytes()
            assert b"SN-R2" in data and b"Smith" not in data

            # FROM, the switch and the items are remembered.
            await _press(app, pilot, "back")
            await _press(app, pilot, "hand_receipts")
            assert app.screen.query_one("#fill_to", Switch).value is False
            assert app.screen.query_one("#issued_from", Input).value == "HHC Arms Room"
            extras = app.screen.query_one("#extra_items", DataTable)
            assert [extras.get_row_at(i)[0] for i in range(3)] == ["*", "", "*"]
            await _press(app, pilot, "remove_item")
            assert [row["description"] for row in _db.list_receipt_items(conn)] == [
                "Bipod", "Magazine [30 rd]",
            ]  # fmt: skip


def test_hand_receipt_fits_everything():
    """Long items run on into the next row, and long lists onto a second page."""
    from arms import da2062

    words = [f"word{n}" for n in range(60)]
    items = [da2062.Item(" ".join(words))] + [da2062.Item(f"Item-{n}") for n in range(20)]
    data = da2062.build_pdf([da2062.Receipt(items, "Long recipient " * 12)], "Long name " * 12)
    assert all(word.encode() in data for word in words)
    assert data.count(b"(EA)") == 21, "a continued item should still count once"
    assert b"(Page 2 of 2)" in data


def test_inventory_counts(tmp_path):
    """The corner of the Inventories screen: what ARMS has, to copy from."""

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        conn = app.conn
        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user_by_username(conn, _add_user(conn)))
            for n, name in enumerate(("M4 Carbine", "m4  carbine", "M17 [red]", "M240B", "M249", "M320")):
                _db.create_weapon(conn, f"R{n}", f"SN-{n}", name)
            _db.create_optic(conn, "A-1", "ACOG")
            _db.set_material_number(conn, "M4 CARBINE", "1005-01-231-0973")
            for n in range(10):
                _db.save_inventory_item(conn, None, "", f"Item {n}", 1)
            await pilot.pause()
            await _press(app, pilot, "inventories")
            _buttons_on_screen(app)
            counts = app.screen.query_one("#arms_counts", DataTable)
            rows = [[str(cell) for cell in counts.get_row_at(n)] for n in range(counts.row_count)]
            assert rows[0] == ["M17 \\[red]", "", "1"]
            assert rows[-1] == ["ACOG", "", "1"] and len(rows) == 6, "optics after the weapons"
            assert ["M4 Carbine", "1005-01-231-0973", "2"] in rows

            # Enter copies one into the form; nothing is saved until Save.
            counts.focus()
            counts.move_cursor(row=rows.index(["M4 Carbine", "1005-01-231-0973", "2"]))
            await pilot.press("enter")
            await pilot.pause()
            assert len(_db.list_inventory_items(conn)) == 10
            await _press(app, pilot, "save")
            added = tuple(_db.list_inventory_items(conn)[-1])[1:4]
            assert added == ("1005-01-231-0973", "M4 Carbine", 2)
            assert app.screen.query_one("#inventory_items", DataTable).row_count == 11

    asyncio.run(run())


def test_inventories(tmp_path):
    cups = tmp_path / "cups"
    cups.mkdir()

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        conn = app.conn

        async def fill(**values):
            for field, value in values.items():
                app.screen.query_one(f"#{field}", Input).value = value
            await _press(app, pilot, "save")

        async def print_them():
            """The lp arguments and the pages of the printed job."""
            screen = app.screen
            await _press(app, pilot, "print_inventories")
            await app.workers.wait_for_complete()
            await pilot.pause()
            _buttons_on_screen(app)
            await _press(app, pilot, "print")
            for _ in range(100):
                if app.screen is screen:
                    break
                await asyncio.sleep(0.05)
            assert app.screen is screen
            return (cups / "args").read_text(), _pdf_pages((cups / "job.pdf").read_bytes())

        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user_by_username(conn, _add_user(conn)))
            _db.create_weapon(conn, "R1", "SN-1", "M249 SAW")
            await pilot.pause()
            _buttons_on_screen(app)
            await _press(app, pilot, "inventories")
            _buttons_on_screen(app)
            table = app.screen.query_one("#inventory_items", DataTable)
            assert table.row_count == 0, "weapons aren't listed"
            for button in ("print_inventories", "edit_item", "remove_item", "move_up", "move_down"):
                await _press(app, pilot, button)
                assert str(app.screen.query_one("#error", Label).render()), button

            await _press(app, pilot, "add_item")
            _buttons_on_screen(app)
            await fill(stock_number="1005-01-231-0973")
            assert "description" in str(app.screen.query_one("#error", Label).render())
            await fill(description="M4 Carbine", quantity="0")
            assert "whole number" in str(app.screen.query_one("#error", Label).render())
            await fill(quantity="45")
            await _press(app, pilot, "add_item")
            await fill(description="Rack [steel]")
            await _press(app, pilot, "add_item")
            await fill(description="Mistake")
            table.move_cursor(row=2)
            await _press(app, pilot, "remove_item")
            table.move_cursor(row=1)
            await _press(app, pilot, "edit_item")
            await fill(quantity="6")
            rows = [tuple(row)[1:4] for row in _db.list_inventory_items(conn)]
            assert rows == [("1005-01-231-0973", "M4 Carbine", 45), ("", "Rack [steel]", 6)]
            assert table.row_count == 2

            # Moving: the cursor follows the item, and the ends stay put.
            def order():
                shown = [table.get_row_at(i)[2] for i in range(table.row_count)]
                assert shown == [row["quantity"] for row in _db.list_inventory_items(conn)]
                return shown

            _db.save_inventory_item(conn, None, "", "Third", 3)
            await _press(app, pilot, "move_down")  # the rack, in row 1
            assert order() == [45, 3, 6] and table.cursor_row == 2
            await _press(app, pilot, "move_down")
            assert order() == [45, 3, 6] and table.cursor_row == 2
            for _ in range(3):
                await pilot.press("alt+u")
                await pilot.pause()
            assert order() == [6, 45, 3] and table.cursor_row == 0
            # In a sorted table, it moves in the order they print.
            table.focus()
            await pilot.press("]", "]")
            await pilot.pause()
            assert [table.get_row_at(i)[2] for i in range(3)] == [3, 6, 45]
            table.move_cursor(row=0)
            await _press(app, pilot, "move_up")
            assert order() == [6, 3, 45] and table.cursor_row == 1
            await _press(app, pilot, "remove_item")
            _db.save_inventory_item(conn, None, "", "Added last", 1)
            assert [row["quantity"] for row in _db.list_inventory_items(conn)] == [6, 45, 1]
            _db.delete_inventory_item(conn, _db.list_inventory_items(conn)[2]["id"])

            # One page each: two sheets, printed on one side.
            args, pages = await print_them()
            assert args.endswith("-o sides=one-sided\n")
            assert len(pages) == 2
            for page, name in zip(pages, (b"(Opening)", b"(Closing)")):
                for text in (
                    name, b"(Arms Room)", b"(1005-01-231-0973)", b"(M4 Carbine)", b"(45)",
                    b"(Rack [steel])", b"(6)", b"(Page 1 of 1)",
                ):  # fmt: skip
                    assert text in page, (name, text)
                assert b"(EA)" not in page and b"M249" not in page
            assert b"(Closing)" not in pages[0] and b"(Opening)" not in pages[1]

            # Exactly full, then one more: it goes on the back.
            for n in range(17):
                _db.save_inventory_item(conn, None, "", f"Item {n}", 1)
            args, pages = await print_them()
            assert len(pages) == 2 and "one-sided" in args
            _db.save_inventory_item(conn, None, "", "On the back", 1)
            args, pages = await print_them()
            assert args.endswith("-o sides=two-sided-short-edge\n")
            assert [b"(On the back)" in page for page in pages] == [False, True] * 2
            assert b"(Closing)" in pages[2]

            # Three pages: Closing still starts on a sheet of its own.
            for n in range(22):
                _db.save_inventory_item(conn, None, "", f"More {n}", 1)
            args, pages = await print_them()
            assert len(pages) == 7 and pages[3] == b"" and b"(Closing)" in pages[4]
            assert b"(Page 3 of 3)" in pages[6]

            # The buttons stay in reach with a long list.
            await _press(app, pilot, "back")
            await _press(app, pilot, "inventories")
            assert app.screen.query_one("#inventory_items", DataTable).row_count == 42
            for button in app.screen.query(Button):
                assert app.screen.query_one(".panel").content_region.contains_region(button.region)

    with _redirected_banner_path(), _fake_cups(cups):
        asyncio.run(run())


def test_weapon_cards():
    with _redirected_banner_path(), tempfile.TemporaryDirectory() as cups:
        with _fake_cups(Path(cups)):
            asyncio.run(_run_weapon_cards(Path(cups)))


async def _run_weapon_cards(cups: Path):
    """DA 3749s, one per ticked weapon: four a page single-sided, or eight a
    sheet with the reverses on the back, on an 80x24 terminal."""
    import re

    from textual.widgets import Switch

    from arms import da3749

    with tempfile.TemporaryDirectory() as tmp:
        app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
        conn = app.conn

        async def save(name):
            await _press(app, pilot, "print_cards")
            await app.workers.wait_for_complete()
            await pilot.pause()
            for button in app.screen.query(Button):
                assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"
            app.screen.query_one("#pdf_path", Input).value = str(Path(tmp) / name)
            await _press(app, pilot, "save_pdf")
            return (Path(tmp) / f"{name}.pdf").read_bytes()

        async def print_args():
            await _press(app, pilot, "print_cards")
            await app.workers.wait_for_complete()
            await _press(app, pilot, "print")
            for _ in range(100):
                if app.screen is screen:
                    break
                await asyncio.sleep(0.05)
            return (cups / "args").read_text()

        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user_by_username(conn, _add_user(conn)))
            for n in (10, 2, 3, 4, 5, 6, 7, 8, 9):
                _db.create_weapon(conn, f"R{n}", f"SN-{n}", "M4 Carbine")
            person = _db.create_personnel(conn, "Smith", "SGT", "HQ")
            _db.assign_personnel(conn, _db.get_weapon_by_serial(conn, "SN-2")["id"], person)
            _db.set_material_number(conn, "m4  carbine", "1005-01-231-0973")
            await pilot.pause()

            await _press(app, pilot, "weapon_cards")
            screen = app.screen
            table = screen.query_one("#card_weapons", DataTable)
            await _press(app, pilot, "print_cards")
            assert "at least one weapon" in str(screen.query_one("#error", Label).render())
            assert app.focused is table
            table.set_filter("smith")
            assert [table.get_row_at(i)[1] for i in range(table.row_count)] == ["R2"]
            await pilot.press("space")
            table.set_filter("")
            screen.query_one("#unit", Input).value = "HHC 1-22 IN"

            data = await save("one")
            assert data.count(b"/Type /Page ") == 1
            for text in (b"(HHC 1-22 IN)", b"(R2)", b"(1005-01-231-0973)", b"(SN-2)", b"(M4 Carbine)",
                         b"(Arms Room)", b"(Smith)"):  # fmt: skip
                assert text in data, text
            assert b"SGT Smith" not in data, "grade is written in"
            assert await print_args() == "-d Arms_Room -t DA Form 3749 -o sides=one-sided\n"

            # Every weapon, in stock number order; only R2 is assigned.
            await _press(app, pilot, "select_all")
            assert "Selected: 9 (3 sheets)" in str(screen.query_one("#summary", Static).render())
            data = await save("single")
            assert data.count(b"/Type /Page ") == 3
            assert data.count(b"(Smith)") == 1 and data.count(b"(INSTRUCTIONS)") == 9
            assert re.findall(rb"\((R\d+)\)", data) == [f"R{n}".encode() for n in range(2, 11)]

            screen.query_one("#double_sided", Switch).focus()
            await pilot.press("space")
            assert "(2 sheets)" in str(screen.query_one("#summary", Static).render())
            data = await save("double")
            assert data.count(b"/Type /Page ") == 4, "two sheets, each front and back"
            assert data.count(b"(INSTRUCTIONS)") == 9
            assert await print_args() == "-d Arms_Room -t DA Form 3749 -o sides=two-sided-long-edge\n"

            # The unit and the switch are remembered.
            await _press(app, pilot, "back")
            await _press(app, pilot, "weapon_cards")
            assert app.screen.query_one("#unit", Input).value == "HHC 1-22 IN"
            assert app.screen.query_one("#double_sided", Switch).value is True

    # Double-sided, a reverse is behind its own front: card 9 is alone at the
    # left of the second sheet, so its reverse is at the right of the back.
    cards = [da3749.Card("", f"R{n}", "", "", "") for n in range(9)]
    pages = da3749.build_pdf(cards, double_sided=True).split(b"/Type /Page ")
    fronts = re.findall(rb"([\d.]+) [\d.]+ Td \(R8\)", pages[3])
    backs = re.findall(rb"([\d.]+) [\d.]+ Td \(INSTRUCTIONS\)", pages[4])
    assert len(fronts) == len(backs) == 1
    front_left, reverse_left = float(fronts[0]) - 178.795, float(backs[0]) - 92.25
    assert abs((612 - reverse_left) - (front_left + da3749._FRAME_WIDTH)) < 0.01


def test_security_checks_default_month():
    """This month, or the next one in a month's last seven days."""
    from datetime import date

    from arms.screens.security_checks import default_month

    assert default_month(date(2026, 12, 1)) == (2026, 12)
    assert default_month(date(2026, 12, 24)) == (2026, 12)
    assert default_month(date(2026, 12, 25)) == (2027, 1)
    assert default_month(date(2026, 12, 31)) == (2027, 1)
    assert default_month(date(2027, 2, 21)) == (2027, 2)
    assert default_month(date(2027, 2, 22)) == (2027, 3)
    assert default_month(date(2028, 2, 22)) == (2028, 2), "leap year"


def test_security_checks(monkeypatch):
    monkeypatch.setenv("ARMS_DEDICATED", "1")  # the Dashboard at its fullest
    with _redirected_banner_path(), tempfile.TemporaryDirectory() as cups:
        with _fake_cups(Path(cups)):
            asyncio.run(_run_security_checks(Path(cups)))


async def _run_security_checks(cups: Path):
    """SF 701 and SF 702s for a month, on an 80x24 terminal."""
    from datetime import date

    from textual.widgets import Select

    from arms import sf701
    from arms.screens.security_checks import default_month

    with tempfile.TemporaryDirectory() as tmp:
        app = ArmsApp(db_path=Path(tmp) / "arms_test.db")

        async def save(button, name):
            await _press(app, pilot, button)
            await app.workers.wait_for_complete()
            await pilot.pause()
            _buttons_on_screen(app)
            app.screen.query_one("#pdf_path", Input).value = str(Path(tmp) / name)
            await _press(app, pilot, "save_pdf")
            assert app.screen is screen
            return (Path(tmp) / f"{name}.pdf").read_bytes()

        def value(field):
            return screen.query_one(f"#{field}", Input).value

        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            _buttons_on_screen(app)
            await _press(app, pilot, "security_checks")
            screen = app.screen
            year, month = default_month(date.today())
            assert screen.query_one("#month", Select).value == month
            assert value("year") == str(year)
            assert value("room") == "Arms Room"
            assert value("division") == value("building") == value("containers") == ""

            screen.query_one("#month", Select).value = 1
            screen.query_one("#year", Input).value = "2027"
            screen.query_one("#division", Input).value = "HHC 1-22 IN"
            screen.query_one("#building", Input).value = "1234"
            screen.query_one("#containers", Input).value = "A-1, A-2,, A-1"
            screen.query_one("#item_1", Input).value = "Doors locked"
            screen.query_one("#item_3", Input).value = "Alarm activated"
            await pilot.pause()

            data = await save("print_701", "sf701")
            assert data.count(b"/Type /Page ") == 1 and b"/MediaBox [0 0 792.00 612.00]" in data
            for text in (b"(HHC 1-22 IN)", b"(Arms Room)", b"(January 2027)", b"(Doors locked)",
                         b"(Alarm activated)"):  # fmt: skip
                assert text in data, text

            data = await save("print_702", "sf702")
            assert data.count(b"/Type /Page ") == 2, "one per container, repeats left out"
            assert data.count(b"(January 2027)") == 4, "in both columns"
            for text in (b"(A-1)", b"(A-2)", b"(1234)", b"(Arms Room)"):
                assert data.count(text) == 2 if text in (b"(1234)", b"(Arms Room)") else 1, text
            assert b"(HHC 1-22 IN)" not in data

            # Printed one-sided, so no container is on the back of another.
            await _press(app, pilot, "print_702")
            await app.workers.wait_for_complete()
            await _press(app, pilot, "print")
            for _ in range(100):
                if app.screen is screen:
                    break
                await asyncio.sleep(0.05)
            assert (cups / "args").read_text() == "-d Arms_Room -t SF 702 -o sides=one-sided\n"

            # Without containers, one sheet with the box left to write in.
            screen.query_one("#containers", Input).value = ""
            screen.query_one("#room", Input).value = ""
            await pilot.pause()
            data = await save("print_702", "blank")
            assert data.count(b"/Type /Page ") == 1 and b"(Arms Room)" not in data

            screen.query_one("#item_8", Input).value = "word " * 200
            await _press(app, pilot, "print_701")
            assert "Item 8 is too long" in str(screen.query_one("#error", Label).render())
            assert app.screen is screen
            screen.query_one("#year", Input).value = "27"
            await _press(app, pilot, "print_702")
            assert "Enter a year" in str(screen.query_one("#error", Label).render())
            screen.query_one("#item_8", Input).value = "Windows closed"
            await pilot.pause()

            # Remembered, except the month; a room cleared stays cleared.
            await _press(app, pilot, "back")
            await _press(app, pilot, "security_checks")
            screen = app.screen
            assert screen.query_one("#month", Select).value == month
            assert value("year") == str(year)
            assert value("room") == ""
            assert (value("division"), value("building")) == ("HHC 1-22 IN", "1234")
            assert [value(f"item_{n}") for n in range(1, sf701.ITEM_COUNT + 1)] == [
                "Doors locked", "", "Alarm activated", "", "", "", "", "Windows closed",
            ]  # fmt: skip

    # A long item gets smaller type and more lines, all of it printed.
    item = "Security alarm(s) and related equipment have been activated (where appropriate)."
    data = sf701.build_pdf(sf701.Checklist(items=[item]))
    assert b"(Security alarm\\(s\\) and related)" in data
    assert b"(\\(where appropriate\\).)" in data


def test_signouts_record_optics():
    with _redirected_banner_path():
        asyncio.run(_run_signouts_record_optics())


async def _run_signouts_record_optics():
    """A sign-out keeps the optic that went out with the weapon, whatever
    happens to that optic later."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        # A database from before optics were recorded, with a weapon out that
        # has an optic assigned now.
        old = _db.connect(db_path)
        old.execute("ALTER TABLE signouts DROP COLUMN optics")
        user_id = _db.get_user_by_username(old, _add_user(old))["id"]
        person = _db.create_personnel(old, "Smith", "SGT", "")
        for n in range(1, 4):
            _db.create_weapon(old, f"R{n}", f"SN-{n}", "M4 Carbine")
        old.execute(
            "INSERT INTO signouts (item_id, personnel_id, signed_out_by, signed_out_at) VALUES (1, ?, ?, '2026-01-01')",
            (person, user_id),
        )
        _db.set_weapon_status(old, 1, "signed_out")
        _db.assign_optic(old, _db.create_optic(old, "A-1", "ACOG"), 1)
        acog = _db.create_optic(old, "A-2", "ACOG [4x]")
        _db.assign_optic(old, acog, 2)
        old.commit()
        old.close()

        app = ArmsApp(db_path=db_path)
        conn = app.conn
        async with app.run_test(size=(120, 50)) as pilot:
            app.login(_db.get_user(conn, user_id))
            await pilot.pause()

            await _press(app, pilot, "signout")
            table = app.screen.query_one("#weapons_table", DataTable)
            assert "ACOG [4x] A-2" in str(table._get_row_renderables(0).cells[4])
            for _ in range(2):  # R2 with its optic, then R3 without one
                app.screen.query_one("#personnel", Select).value = person
                await pilot.pause()
                await _press(app, pilot, "signout")
            messages = [n.message for n in app._notifications]
            assert any("(SN-2) with ACOG [4x] A-2 to SGT Smith." in m for m in messages), messages
            assert any("(SN-3) to SGT Smith." in m for m in messages), messages
            await _press(app, pilot, "back")

            # Moved to another weapon and then deleted: the record stays.
            _db.assign_optic(conn, acog, 3)
            _db.delete_optic(conn, acog)

            await _press(app, pilot, "signin")
            table = app.screen.query_one("#signouts_table", DataTable)
            shown = [str(table._get_row_renderables(i).cells[6]).strip() for i in range(3)]
            assert shown == ["not recorded", "ACOG [4x] A-2", ""]
            table.set_filter("a-2")
            assert table.row_count == 1 and str(table.get_cell_at((0, 2))) == "SN-2"
            await _press(app, pilot, "signin")
            assert any(
                n.message == "Signed in 1 weapon. Check for: ACOG [4x] A-2." for n in app._notifications
            )
            await _press(app, pilot, "back")

            await _press(app, pilot, "weapons")
            app.screen.query_one("#weapons_table", DataTable).move_cursor(row=1)
            await _press(app, pilot, "history")
            history = app.screen.query_one("#signout_history", DataTable)
            assert "ACOG [4x] A-2" in str(history._get_row_renderables(0).cells[1])


def test_optic_history_screen():
    with _redirected_banner_path():
        asyncio.run(_run_optic_history_screen())


async def _run_optic_history_screen():
    """An optic's history follows it across weapons and serial corrections."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        # A 0.15.0 database, from before former serials were kept.
        old = _db.connect(db_path)
        old.execute("ALTER TABLE optics DROP COLUMN former_serials")
        old.execute("INSERT INTO optics (serial_number, optic_type) VALUES ('A-l', 'ACOG [4x]')")
        old.commit()
        old.close()

        app = ArmsApp(db_path=db_path)
        conn = app.conn
        user_id = _db.get_user_by_username(conn, _add_user(conn))["id"]
        optic = _db.get_optic_by_serial(conn, "A-l")["id"]
        other = _db.create_optic(conn, "B-1", "M68")
        weapons = [_db.create_weapon(conn, f"R{n}", f"SN-{n}", "M4 Carbine") for n in (1, 2, 3)]
        people = [_db.create_personnel(conn, name, "SGT", "") for name in ("Smith", "Jones")]

        def sign_out(weapon, person, day):
            return _db.open_signout(conn, weapon, person, user_id, day, None, "", "")

        _db.assign_optic(conn, optic, weapons[0])
        _db.close_signout(conn, sign_out(weapons[0], people[0], "2026-01-01"), user_id, "2026-01-02", "", "lens [scratched]")
        _db.update_optic(conn, optic, "A-1", "ACOG [4x]", "")  # typo fixed
        _db.assign_optic(conn, optic, weapons[1])
        sign_out(weapons[1], people[1], "2026-02-01")
        _db.assign_optic(conn, other, weapons[2])
        unrecorded = sign_out(weapons[2], people[0], "2026-03-01")

        async with app.run_test(size=(80, 24)) as pilot:
            app.login(_db.get_user(conn, user_id))
            await pilot.pause()
            await _press(app, pilot, "optics")
            # The second button row has to fit across 80 columns.
            panel = app.screen.query_one(".panel")
            for button in app.screen.query(".actions Button"):
                assert button.region.right <= panel.content_region.right, button.id

            await _press(app, pilot, "history")
            table = app.screen.query_one("#optic_history", DataTable)
            rows = [[str(c).strip() for c in table._get_row_renderables(i).cells] for i in range(table.row_count)]
            assert [r[:5] for r in rows] == [
                ["R2", "SN-2", "SGT Jones", "2026-02-01", "-"],
                ["R1", "SN-1", "SGT Smith", "2026-01-01", "2026-01-02"],
            ]
            assert rows[1][8:] == ["", "lens [scratched]"]
            assert "ACOG [4x] (Serial A-1)" in str(app.screen.query_one("#title").render())
            assert "R2 M4 Carbine (SN-2)" in str(app.screen.query_one("#assigned").render())
            assert not app.screen.query_one("#unrecorded").display
            await _press(app, pilot, "back")

            # Sign-outs with nothing recorded are counted, not silently left out.
            conn.execute("UPDATE signouts SET optics = NULL WHERE id = ?", (unrecorded,))
            app.screen.query_one("#optics_table", DataTable).move_cursor(row=1)
            await _press(app, pilot, "history")
            assert app.screen.query_one("#optic_history", DataTable).row_count == 0
            note = app.screen.query_one("#unrecorded")
            assert note.display and "1 older" in str(note.render())
            assert "now: R3" in str(app.screen.query_one("#assigned").render())

        # Once another optic has the old serial, its sign-outs are that optic's.
        reused = _db.create_optic(conn, "A-l", "ACOG")
        assert [r["serial_number"] for r in _db.optic_history(conn, reused)] == ["SN-1"]
        assert [r["serial_number"] for r in _db.optic_history(conn, optic)] == ["SN-2"]


def test_signout_and_signin_notes_are_both_kept():
    with _redirected_banner_path():
        asyncio.run(_run_signout_and_signin_notes_are_both_kept())


async def _run_signout_and_signin_notes_are_both_kept():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "arms_test.db"
        # From when signing in overwrote the sign-out notes: one closed
        # sign-out (its notes are from sign-in) and one still open.
        old = _db.connect(db_path)
        user_id = _db.get_user_by_username(old, _add_user(old))["id"]
        person = _db.create_personnel(old, "Smith", "SGT", "")
        weapon = _db.create_weapon(old, "R1", "SN-1", "M4 Carbine")
        _db.close_signout(
            old, _db.open_signout(old, weapon, person, user_id, "2026-01-01", None, "", "from sign-in"),
            user_id, "2026-01-02", "", "",
        )
        _db.open_signout(old, weapon, person, user_id, "2026-02-01", None, "", "two [mags]")
        old.execute("ALTER TABLE signouts DROP COLUMN notes_in")
        old.commit()
        old.close()
        _db.connect(db_path).close()  # migrates; opening again must change nothing

        app = ArmsApp(db_path=db_path)
        async with app.run_test(size=(120, 50)) as pilot:
            app.login(_db.get_user(app.conn, user_id))
            await pilot.pause()

            async def history_notes():
                await _press(app, pilot, "weapons")
                await _press(app, pilot, "history")
                table = app.screen.query_one("#signout_history", DataTable)
                notes = [
                    [str(c).strip() for c in table._get_row_renderables(i).cells[8:]]
                    for i in range(table.row_count)
                ]
                await _press(app, pilot, "back")
                await _press(app, pilot, "back")
                return notes

            assert await history_notes() == [["two [mags]", ""], ["", "from sign-in"]]
            await _press(app, pilot, "signin")
            app.screen.query_one("#notes", Input).value = "one mag short"
            await _press(app, pilot, "signin")
            await _press(app, pilot, "back")
            assert await history_notes() == [["two [mags]", "one mag short"], ["", "from sign-in"]]


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o7777


def test_moves_old_data_to_shared_folder(monkeypatch, tmp_path):
    """Up to 0.15.3 the database and banner were under each account's home."""
    home, shared = tmp_path / "home", tmp_path / "opt"
    monkeypatch.setenv("HOME", str(home))
    shared.mkdir()
    shared.chmod(0o2770)
    old = _storage.legacy_db_path()
    conn = _db.connect(old)
    _add_user(conn)
    (old.parent / "backups").mkdir()
    (old.parent / "backups" / "arms-auto-2026-01-01.db").write_bytes(b"a backup")
    banner = _storage.legacy_banner_path()
    banner.parent.mkdir(parents=True)
    banner.write_text("B CO")

    # Moving a database that's in use would lose whatever is added to it next.
    with pytest.raises(_storage.StorageError, match="Quit that one first"):
        _storage.prepare(shared)
    assert old.exists() and not list(shared.iterdir())
    conn.close()

    notice = _storage.prepare(shared)
    _storage.move_banner(shared / "banner.txt")
    assert "is now in" in notice
    assert not old.exists() and old.with_name("arms.db.moved").exists()
    assert (shared / "banner.txt").read_text() == "B CO" and not banner.exists()
    assert (shared / "backups" / "arms-auto-2026-01-01.db").read_bytes() == b"a backup"
    assert not list((old.parent / "backups").iterdir())
    for name in ("arms.db", "banner.txt", "backups/arms-auto-2026-01-01.db"):
        assert _mode(shared / name) == 0o660, name
    assert _mode(shared / "backups") == 0o2770
    assert sorted(p.name for p in shared.iterdir()) == ["arms.db", "backups", "banner.txt"]
    conn = _db.connect(shared / "arms.db")
    assert _db.has_any_users(conn)
    conn.close()
    assert _storage.prepare(shared) is None, "there's nothing left to move"

    # A second account's old database must not replace the shared one, but
    # its owner has to hear about it.
    before = (shared / "arms.db").read_bytes()
    _db.connect(old).close()
    assert "isn't being used" in _storage.prepare(shared)
    assert old.exists() and (shared / "arms.db").read_bytes() == before


def test_shared_folder_access_and_permissions(tmp_path, monkeypatch):
    # The developer's account may well be in the real one.
    monkeypatch.setattr(_storage, "GROUP", "arms-no-such-group")
    with pytest.raises(_storage.StorageError, match="data-folder"):
        _storage.prepare(tmp_path / "missing")
    closed = tmp_path / "closed"
    closed.mkdir(mode=0o500)
    if os.getuid() != 0:  # root may write anywhere
        with pytest.raises(_storage.StorageError, match="usermod -aG arms-no-such-group"):
            _storage.prepare(closed)

    # Only files in a shared folder are opened up to the group.
    private, shared = tmp_path / "private", tmp_path / "shared"
    for folder, mode, db_mode, folder_mode in (
        (private, 0o755, 0o644, 0o700),
        (shared, 0o2770, 0o660, 0o2770),
    ):
        folder.mkdir()
        folder.chmod(mode)
        old_umask = os.umask(0o022)
        try:
            _add_user(_db.connect(folder / "arms.db"))
            automatic = _backup.auto_backup(folder / "arms.db")
            manual = _backup.manual_backup(folder / "arms.db", folder / "backups")
        finally:
            os.umask(old_umask)
        assert _mode(folder / "arms.db") == db_mode
        assert _mode(folder / "backups") == folder_mode
        assert _mode(automatic) == _mode(manual) == (0o660 if folder == shared else 0o600)


@contextlib.contextmanager
def _fake_system(folder: Path, monkeypatch):
    """Makes ARMS think it's on a dedicated system, with stand-ins for every
    command arms/system.py runs. Like _fake_cups(), any test that opens the
    System menu must use this, or it could reconfigure or shut down the real
    computer. `sudo` logs its arguments and standard input to `folder`/log."""
    (folder / "timezone").write_text("Etc/UTC")
    (folder / "wlan").write_text("unavailable:")
    (folder / "unit").write_text("inactive")
    (folder / "ssh").write_text("inactive")
    (folder / "extras").write_text("printing:cups ipp-usb\npublications:\nbanner:figlet\n")
    scripts = {
        "sudo": f'cd "{folder}"\necho "run: $*" >> log\nshift 2\ncase "$1" in\n'
        "set-timezone) printf %s \"$2\" > timezone ;;\n"
        "wifi-on) echo disconnected: > wlan ;;\n"
        "wifi-scan) printf 'Arms\\\\: [Room]:40:WPA2\\nArms\\\\: [Room]:70:WPA2\\n:90:\\nCorp:80:WPA2 802.1X\\n' ;;\n"
        "wifi-connect) cat > stdin; if grep -q wrongpass stdin; then\n"
        "echo 'Error: Timeout expired (45 seconds)' >&2; exit 1; fi\n"
        "echo 'connected:Arms\\: [Room]' > wlan ;;\n"
        "set-ssh) if [ \"$2\" = on ]; then echo active; else echo inactive; fi > ssh ;;\n"
        "update-linux|update-arms|install-extras) echo active > unit ;;\n"
        "wifi-forget) echo disconnected: > wlan ;;\n"
        "set-address) if [ -e denied ]; then echo 'sudo: a password is required' >&2; exit 1; fi ;;\n"
        "esac\n",
        "arms-dedicated": f'cd "{folder}"\n[ "$*" = extras ] || exit 2\ncat extras\n',
        # `unit` holds the state of the update, `ssh` that of the SSH server.
        "systemctl": f'cd "{folder}"\ncase "$*" in\n'
        '*arms-update*) echo LoadState=loaded; echo "ActiveState=$(cat unit)" ;;\n'
        '*" ssh.service") echo LoadState=loaded; echo "ActiveState=$(cat ssh)" ;;\n'
        "*) echo LoadState=not-found; echo ActiveState=inactive ;;\nesac\n",
        "nmcli": f'cd "{folder}"\ncase "$*" in\n'
        '*"DEVICE,TYPE,STATE,CONNECTION device") echo "eth0:ethernet:connected:Wired 1"\n'
        'echo "wlan0:wifi:$(cat wlan)"; echo "lo:loopback:unmanaged:" ;;\n'
        "*'device show eth0') printf 'GENERAL.HWADDR:AA:BB:CC:DD:EE:FF\\nGENERAL.CON-UUID:u1\\n"
        "IP4.ADDRESS[1]:10.0.0.5/24\\nIP4.GATEWAY:10.0.0.1\\nIP4.DNS[1]:10.0.0.2\\nIP4.DNS[2]:10.0.0.3\\n' ;;\n"
        "*'device show wlan0') if grep -q ^connected wlan; then\n"
        "printf 'GENERAL.CON-UUID:u2\\nIP4.ADDRESS[1]:10.1.0.5/24\\n'; fi ;;\n"
        "*ipv4.method*) echo auto ;;\nesac\n",
        "timedatectl": f'cd "{folder}"\ncase "$*" in\n'
        "*Timezone*) cat timezone ;;\n*NTP*) echo no ;;\n"
        "list-timezones) printf 'America/New_York\\nAsia/Seoul\\nEtc/UTC\\n' ;;\nesac\n",
        "ip": 'echo \'[{"ifname":"eth0","addr_info":[{"family":"inet","local":"10.0.0.5"}]}]\'\n',
        # sdb is a USB disk the system runs from, so it must not be offered.
        "lsblk": "cat <<'X'\n"
        '{"blockdevices": [{"name":"sda","tran":"sata","fstype":"vfat","label":null,"size":"1G","mountpoint":null},'
        '{"name":"sdb","tran":"usb","fstype":null,"label":null,"size":"9G","mountpoint":null,"children":['
        '{"name":"sdb1","tran":null,"fstype":"vfat","label":"boot","size":"1G","mountpoint":null},'
        '{"name":"sdb2","tran":null,"fstype":"ext4","label":null,"size":"8G","mountpoint":"/"}]},'
        '{"name":"sdc","tran":"usb","fstype":null,"label":null,"size":"4G","mountpoint":null,"children":['
        '{"name":"sdc1","tran":null,"fstype":"exfat","label":"STICK","size":"4G","mountpoint":null}]}]}\nX\n',
    }
    for name, body in scripts.items():
        (folder / name).write_text("#!/bin/sh\n" + body)
        (folder / name).chmod(0o755)
    (folder / "usb").mkdir()
    # Set first so that monkeypatch restores it after set_timezone() changes it.
    monkeypatch.setenv("TZ", "Etc/UTC")
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("ARMS_DEDICATED", "1")
    monkeypatch.setattr(_system, "USB_DIR", folder / "usb")
    monkeypatch.setattr(_mtp, "USB_DEVICES", folder / "phones")  # none, unless _FakePhone adds one
    monkeypatch.setattr(_system, "UPDATE_LOG", folder / "update.log")
    try:
        yield
    finally:
        monkeypatch.undo()
        time.tzset()


def test_system_menu(monkeypatch, tmp_path):
    with _redirected_banner_path(), _fake_system(tmp_path, monkeypatch):
        asyncio.run(_run_system_menu(tmp_path))


def test_save_pdf_to_usb(monkeypatch, tmp_path):
    """From both print dialogs, on an 80x24 terminal."""
    (tmp_path / "system").mkdir()
    (tmp_path / "cups").mkdir()
    folder, usb = tmp_path / "system", tmp_path / "system" / "usb"

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        _db.create_weapon(app.conn, "R1", "SN-1", "M4")
        async with app.run_test(size=(80, 24)) as pilot:

            async def press(button_id):
                await _press(app, pilot, button_id)
                await app.workers.wait_for_complete()
                await pilot.pause()

            def log():
                return (folder / "log").read_text().replace("run: -n /usr/bin/arms-dedicated ", "").splitlines()

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            await press("mal")
            mal = app.screen
            name = f"MAL-{_db.now_str()}"

            for expected in (f"{name}.pdf", f"{name}-2.pdf"):  # never overwrites
                await press("print_mal")
                for button in app.screen.query(Button):
                    assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"
                await press("usb_pdf")
                await press("save_to_usb")
                assert app.screen is mal, "saving should close both dialogs"
                assert (usb / expected).read_bytes().startswith(b"%PDF-")
                assert log()[-2:] == ["usb-mount sdc1", "usb-unmount"]

            # A typed name is used; cancelling goes back to the print dialog.
            await press("print_mal")
            dialog = app.screen
            dialog.query_one("#pdf_path", Input).value = "/somewhere/B Co: MAL.PDF"
            await press("usb_pdf")
            await press("cancel")
            assert app.screen is dialog
            await press("usb_pdf")
            await press("save_to_usb")
            assert (usb / "B Co- MAL.pdf").exists()

            # A failed save is shown, and the drive is still released.
            await press("print_mal")
            await press("usb_pdf")
            usb.rename(folder / "gone")
            await press("save_to_usb")
            assert "Could not save" in str(app.screen.query_one("#system_error", Label).render())
            assert log()[-1] == "usb-unmount"
            (folder / "gone").rename(usb)
            await press("cancel")
            await press("cancel")
            await press("back")

            await press("hand_receipts")
            app.screen.query_one("#receipt_weapons").focus()
            await pilot.press("ctrl+a")
            await press("print_receipts")
            await press("usb_pdf")
            await press("save_to_usb")
            assert (usb / f"DA2062-{_db.now_str()}.pdf").exists()

    with _redirected_banner_path(), _fake_cups(tmp_path / "cups"), _fake_system(folder, monkeypatch):
        asyncio.run(run())


class _FakePhone:
    """The USB devices Linux would list for a phone, and the phone's side of
    MTP behind os.open() and fcntl.ioctl()."""

    PACKET = 512

    def __init__(self, folder: Path, monkeypatch):
        self.files: dict[str, bytes] = {}
        self.folders = {7: "DCIM", 8: "Download"}
        # More, for browsing: handle -> (parent handle, name, contents or None for a folder).
        self.tree: dict[int, tuple[int, str, bytes | None]] = {}
        self.sd_card = False
        self.locked = self.full = False
        self._received = b""
        self._replies: list[bytes] = []
        interface, device = folder / "1-2:1.0", folder / "1-2"
        for path, text in {
            device / "manufacturer": "Google", device / "product": "Pixel_9",
            device / "busnum": "1", device / "devnum": "5",
            interface / "interface": "MTP", interface / "bInterfaceNumber": "00",
            interface / "ep_81/type": "Bulk", interface / "ep_81/bEndpointAddress": "81",
            interface / "ep_81/wMaxPacketSize": "0200", interface / "ep_01/type": "Bulk",
            interface / "ep_01/bEndpointAddress": "01", interface / "ep_01/wMaxPacketSize": "0200",
            interface / "ep_82/type": "Interrupt", interface / "ep_82/bEndpointAddress": "82",
            # An iPhone and a phone that's only charging, which must not be offered.
            folder / "1-3/idVendor": "05ac", folder / "1-3:1.0/bInterfaceClass": "06",
            folder / "1-3:1.0/bInterfaceSubClass": "01", folder / "1-3:1.0/bInterfaceProtocol": "01",
            folder / "1-4:1.0/bInterfaceClass": "ff",
        }.items():  # fmt: skip
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text + "\n")
        real_open = os.open

        def fake_open(path, *args, **kwargs):
            if path == "/dev/bus/usb/001/005":
                return real_open("/dev/null", os.O_RDWR)
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(_mtp.os, "open", fake_open)
        monkeypatch.setattr(_mtp.fcntl, "ioctl", self._ioctl)

    def _ioctl(self, fd, request, argument):
        if request != _mtp._BULK:
            return 0
        if argument.endpoint == 0x01:
            data = ctypes.string_at(argument.data, argument.length)
            self._received += data
            # As on Android, a transfer only ends with a packet that isn't full.
            if len(data) % self.PACKET or not data:
                self._handle(self._received)
                self._received = b""
            return argument.length
        if not self._replies:
            raise TimeoutError(errno.ETIMEDOUT, "")
        reply = self._replies.pop(0)
        ctypes.memmove(argument.data, reply, len(reply))
        return len(reply)

    def _handle(self, block: bytes):
        length, kind, code, transaction = struct.unpack_from("<IHHI", block)
        assert length == len(block)
        answer, result = None, 0x2001
        if kind == 1:
            parameters = struct.unpack(f"<{(length - 12) // 4}I", block[12:])
            if code in (0x100C, 0x100D):
                self._parameters = parameters or None
                return  # the data comes next
            if code == 0x1004:
                storages = [0x10001, 0x20001] if self.sd_card else [0x10001]
                answer = struct.pack("<I", 0) if self.locked else struct.pack(f"<{len(storages) + 1}I", len(storages), *storages)
            elif code == 0x1005:
                name = {0x10001: "Internal shared storage", 0x20001: "SD card"}[parameters[0]] + "\0"
                answer = struct.pack("<HHHQQI", 3, 2, 0, 1 << 34, 1 << 33, 0)
                answer += bytes([len(name)]) + name.encode("utf-16-le") + b"\0"
            elif code == 0x1007:
                assert parameters[0] in (0x10001, 0x20001) and parameters[1] == 0
                if parameters[0] == 0x20001:
                    handles = []
                else:
                    handles = {0xFFFFFFFF: list(self.folders), 8: [100 + n for n in range(len(self.files))]}.get(parameters[2], [])
                    handles = handles + [h for h, (parent, _, _) in self.tree.items() if parent == parameters[2]]
                answer = struct.pack(f"<{len(handles) + 1}I", len(handles), *handles)
            elif code == 0x1008:
                if parameters[0] in self.tree:
                    _, name, data = self.tree[parameters[0]]
                    format, size = (0x3001, 0) if data is None else (0x3000, len(data))
                elif parameters[0] in self.folders:
                    name, format, size = self.folders[parameters[0]], 0x3001, 0
                else:
                    name, format = list(self.files)[parameters[0] - 100], 0x3000
                    size = len(self.files[name])
                name += "\0"
                answer = struct.pack("<IHHI40x", 0x10001, format, 0, size)
                answer += bytes([len(name)]) + name.encode("utf-16-le")
            elif code == 0x1009:
                if parameters[0] in self.tree:
                    answer = self.tree[parameters[0]][2]
                else:
                    answer = list(self.files.values())[parameters[0] - 100]
        elif code == 0x100C:
            assert self._parameters == (0x10001, 8), "not in the Download folder"
            self._size = struct.unpack_from("<I", block, 12 + 8)[0]
            self._name = block[12 + 53 :][: block[12 + 52] * 2].decode("utf-16-le").rstrip("\0")
            if self.full:
                result = 0x200C
        elif code == 0x100D:
            assert len(block) - 12 == self._size
            self.files[self._name] = block[12:]
        if answer is not None:
            # In two parts, with the header on its own, as some phones do.
            self._replies.append(struct.pack("<IHHI", 12 + len(answer), 2, code, transaction))
            self._replies += [answer[start : start + 16384] for start in range(0, len(answer), 16384)]
            if len(answer) % self.PACKET == 0:
                self._replies.append(b"")
        self._replies.append(struct.pack("<IHHI", 12, 3, result, transaction))


def test_send_to_phone(monkeypatch, tmp_path):
    phone = _FakePhone(tmp_path / "phones", monkeypatch)
    monkeypatch.setattr(_mtp, "USB_DEVICES", tmp_path / "phones")
    [found] = _mtp.phones()
    assert found.name == "Google Pixel 9"
    # Around the sizes of a packet and of a block, less the 12-byte header.
    for size in (0, 1, 499, 500, 501, 1012, 16371, 16372, 16373, 16384, 100_000):
        path = tmp_path / f"{size}.pdf"
        path.write_bytes(os.urandom(size))
        _mtp.send_file(found, path)
        assert phone.files[path.name] == path.read_bytes(), size

    # Fetching a package: only what matches, and not under the phone's own names.
    sizes = (1, 512, 16384, 100_000)
    packages = [os.urandom(size) for size in sizes]
    phone.files.update({f"arms-tui_{size} (1).deb": data for size, data in zip(sizes, packages)})
    phone.files["arms-tui/../../evil.deb"] = b"evil"
    (tmp_path / "fetched").mkdir()
    _mtp.fetch_files(found, "arms-tui*.deb", tmp_path / "fetched")
    fetched = [tmp_path / "fetched" / f"arms-tui-{n}.deb" for n in range(1, 6)]
    assert sorted((tmp_path / "fetched").iterdir()) == fetched
    assert [path.read_bytes() for path in fetched] == [*packages, b"evil"]

    phone.full = True
    with pytest.raises(_mtp.MtpError, match="full"):
        _mtp.send_file(found, path)
    phone.locked = True
    with pytest.raises(_mtp.MtpError, match="Unlock the phone"):
        _mtp.send_file(found, path)


def test_save_to_phone_from_dialogs(monkeypatch, tmp_path):
    """A PDF and a backup, on an 80x24 terminal."""

    async def run():
        phone = _FakePhone(tmp_path / "phones", monkeypatch)
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:

            async def save(*buttons):
                for button_id in buttons:
                    await _press(app, pilot, button_id)
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                app.screen.query_one("#drive", Select).value = "1-2:1.0"  # there's a drive as well
                await pilot.pause()
                for button in app.screen.query(Button):
                    assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"
                await _press(app, pilot, "save_to_usb")
                await app.workers.wait_for_complete()
                await pilot.pause()

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            await save("mal", "print_mal", "usb_pdf")
            [(name, data)] = phone.files.items()
            assert name.startswith(f"MAL-{_db.now_str()}-") and data.startswith(b"%PDF-")
            await _press(app, pilot, "back")
            await save("backups", "usb_backup")
            name, data = list(phone.files.items())[-1]
            assert name.endswith(".db") and data.startswith(b"SQLite format 3")
            assert "usb-mount" not in (tmp_path / "log").read_text()

            # A new version of ARMS can come from a phone too.
            await _press(app, pilot, "back")
            for button_id in ("system", "updates"):
                await _press(app, pilot, button_id)
                await app.workers.wait_for_complete()
                await pilot.pause()
            for button in app.screen.query(Button):
                if button.display:
                    assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"
            app.screen.query_one("#source", Select).value = "1-2:1.0"
            (tmp_path / "update.log").write_text("ARMS-UPDATE: done\n")
            await _press(app, pilot, "install")
            for _ in range(100):
                if "update-arms" in (tmp_path / "log").read_text():
                    break
                await asyncio.sleep(0.05)
            assert (tmp_path / "log").read_text().splitlines()[-1].endswith("update-arms 1-2:1.0")
            (tmp_path / "unit").write_text("inactive")
            await app.workers.wait_for_complete()
            assert "phone-access" in (tmp_path / "log").read_text()

    with _redirected_banner_path(), _fake_cups(tmp_path), _fake_system(tmp_path, monkeypatch):
        asyncio.run(run())


def test_system_menu_only_on_dedicated_systems(monkeypatch):
    monkeypatch.delenv("ARMS_DEDICATED", raising=False)

    async def run():
        with tempfile.TemporaryDirectory() as tmp:
            app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
            async with app.run_test(size=(80, 24)) as pilot:
                app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
                await pilot.pause()
                assert not app.screen.query("#system")

    with _redirected_banner_path():
        asyncio.run(run())


async def _run_system_menu(folder: Path):
    """Network, clock, USB backup and power, on an 80x24 terminal."""
    app = ArmsApp(db_path=folder / "arms_test.db")
    async with app.run_test(size=(80, 24)) as pilot:

        async def settle():
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()

        async def press(button_id):
            await _press(app, pilot, button_id)
            await settle()

        def error():
            return str(app.screen.query_one("#system_error", Label).render())

        def log():
            return (folder / "log").read_text().replace("run: -n /usr/bin/", "").splitlines()

        def check_buttons():
            for button in app.screen.query(Button):
                if button.display:
                    assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"

        app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
        await pilot.pause()
        check_buttons()
        await press("system")
        menu = app.screen
        check_buttons()
        assert "10.0.0.5 (eth0)" in str(menu.query_one("#overview", Static).render())

        # Wi-Fi is off at first, so it asks for the country.
        await press("network")
        network = app.screen
        table = network.query_one("#network_table", DataTable)
        check_buttons()
        assert table.row_count == 2
        assert table.get_row_at(0)[:7] == [
            "Wired", "Connected", "Wired 1", "10.0.0.5/24", "Automatic", "10.0.0.1", "10.0.0.2, 10.0.0.3",
        ]  # fmt: skip
        await press("wifi")
        app.screen.query_one("#country", Input).value = "us"
        await press("turn_on")
        assert log()[-2:] == ["arms-dedicated wifi-on US", "arms-dedicated wifi-scan"]
        check_buttons()
        # Once per name, and not the hidden one.
        assert [(n.ssid, n.signal) for n in app.screen._networks.values()] == [("Corp", 80), ("Arms: [Room]", 70)]

        app.screen.query_one("#network", Select).value = "Corp"
        await pilot.pause()
        await press("connect")
        assert "user name or certificate" in error()
        app.screen.query_one("#network", Select).value = "Arms: [Room]"
        await pilot.pause()
        app.screen.query_one("#password", Input).value = "short"
        await press("connect")
        assert "8 to 63" in error()
        app.screen.query_one("#password", Input).value = "wrongpass"
        await press("connect")
        assert "Check the password" in error()
        app.screen.query_one("#password", Input).value = " right pass"
        await press("connect")
        assert app.screen is network
        assert (folder / "stdin").read_text() == "Arms: [Room]\n right pass\n"
        assert log()[-1] == "arms-dedicated wifi-connect wpa-psk no", "the password must not be an argument"
        assert table.get_row_at(1)[1:4] == ["Connected", "Arms: [Room]", "10.1.0.5/24"]

        # Address: a mistake is caught before anything is changed.
        table.move_cursor(row=0)
        await press("address")
        assert not app.screen.query_one("#address").display
        app.screen.query_one("#method", Select).value = "fixed"
        await pilot.pause()
        check_buttons()
        app.screen.query_one("#gateway", Input).value = "10.9.0.1"
        before = log()
        await press("save")
        assert "same network" in error() and log() == before
        app.screen.query_one("#gateway", Input).value = "10.0.0.1"
        app.screen.query_one("#mask", Input).value = "255.255.255.0"
        (folder / "denied").touch()
        await press("save")
        assert "arms-dedicated enable" in error()
        await press("save")
        (folder / "denied").unlink()
        await press("save")
        assert app.screen is network
        assert log()[-1] == "arms-dedicated set-address eth0 10.0.0.5/24 10.0.0.1 10.0.0.2,10.0.0.3"

        await press("forget")
        assert "Select a Wi-Fi connection" in error()
        table.move_cursor(row=1)
        await press("forget")
        await press("confirm")
        assert log()[-1] == "arms-dedicated wifi-forget wlan0"
        assert table.get_row_at(1)[1] == "Disconnected"
        await press("back")

        # Only what was edited is changed, and ARMS uses the new timezone at once.
        await press("clock")
        check_buttons()
        timezone = app.screen.query_one("#timezone", Input)
        assert timezone.value == "Etc/UTC"
        timezone.value = "seo"
        await press("save")
        assert "Pick a timezone" in error()
        timezone.focus()
        await pilot.press("down", "enter")
        assert timezone.value == "Asia/Seoul"
        await press("save")
        assert app.screen is menu
        assert log()[-1] == "arms-dedicated set-timezone Asia/Seoul"
        assert time.strftime("%z") == "+0900"
        await press("clock")
        app.screen.query_one("#when", Input).value = "2026-01-31 14:30"
        await press("save")
        assert log()[-1] == "arms-dedicated set-clock 2026-01-31 14:30"

        # USB backup: the only drive is preselected, and it's always unmounted.
        await press("usb_backup")
        check_buttons()
        assert app.screen.query_one("#drive", Select).value == "sdc1"
        await press("save_to_usb")
        assert app.screen is menu
        assert log()[-2:] == ["arms-dedicated usb-mount sdc1", "arms-dedicated usb-unmount"]
        assert len(list((folder / "usb").glob("arms-*.db"))) == 1
        (folder / "usb").rename(folder / "gone")
        await press("usb_backup")
        await press("save_to_usb")
        assert "doesn't exist" in error() and log()[-1] == "arms-dedicated usb-unmount"
        await press("cancel")

        await press("shut_down")
        await press("cancel")
        assert "systemctl poweroff" not in log()
        await press("shut_down")
        await press("confirm")
        assert log()[-1] == "systemctl poweroff"
        await press("back")

        # SSH, on the Network screen.
        await press("system")
        await press("network")
        network = app.screen
        check_buttons()
        assert "(SSH) is off" in str(network.query_one("#network_text", Static).render())
        await press("ssh")
        assert "Linux accounts" in str(app.screen.query(Static).first().render())
        await press("confirm")
        assert log()[-1] == "arms-dedicated set-ssh on"
        assert "(SSH) is on" in str(network.query_one("#network_text", Static).render())
        assert str(network.query_one("#ssh", Button).label) == "Turn Off SSH"
        await press("ssh")
        await press("confirm")
        assert log()[-1] == "arms-dedicated set-ssh off"
        await press("back")

        # Updates: shows progress, and can't be closed until it's done.
        async def until(condition):
            for _ in range(100):
                await asyncio.sleep(0.05)
                if condition():
                    return
            raise AssertionError("timed out")

        def update_text():
            return str(app.screen.query_one("#update_text", Static).render())

        def finish(text):
            (folder / "update.log").write_text(text)
            (folder / "unit").write_text("inactive")

        await press("updates")
        check_buttons()
        source = app.screen.query_one("#source", Select)
        assert source.value == "sdc1", "a drive that's plugged in is probably there for this"
        source.value = "linux"
        (folder / "update.log").write_text("Get:1 [arm64]\n")
        await _press(app, pilot, "install")
        await until(lambda: "Get:1 [arm64]" in update_text())
        assert log()[-1] == "arms-dedicated update-linux"
        assert app.screen.query_one("#close", Button).disabled
        with pytest.raises(_system.CommandError, match="still being installed"):
            _system.restart()
        finish("Get:1\nE: No network\nmore\nARMS-UPDATE: failed\n")
        await until(lambda: error() == "No network")
        await settle()
        await _press(app, pilot, "install")
        finish("ARMS-UPDATE: nothing\n")
        await until(lambda: "up to date" in update_text())
        await settle()

        # A new ARMS: backed up first, and then there's no way but to restart.
        source.value = "sdc1"
        await _press(app, pilot, "install")
        await until(lambda: "Installing." in update_text())
        assert log()[-1] == "arms-dedicated update-arms sdc1"
        assert len([b for b in (folder / "backups").glob("*.db") if not _backup.is_automatic(b)]) == 1
        finish("ARMS-UPDATE: done\n")
        await until(lambda: "Restart the computer" in update_text())
        await settle()
        assert [b.id for b in app.screen.query(Button) if b.display] == ["restart"]
        await press("restart")
        assert log()[-1] == "systemctl reboot"
        app.pop_screen()

        # Recommended packages: what's missing is ticked, and only that gets installed.
        await press("packages")
        check_buttons()
        table = app.screen.query_one("#packages_table", CheckableDataTable)
        rows = [table.get_row_at(row) for row in range(3)]
        assert [row[0] for row in rows] == ["*", "", "*"]
        assert [row[2] for row in rows] == ["cups and 1 more", "Nothing, it's ready", "figlet"]
        install = app.screen.query_one("#install", Button)
        assert install.label.plain == "Install (2)"
        await pilot.press("space", "down", "space")  # not printing; publications has everything
        await pilot.pause()
        assert install.label.plain == "Install (1)"
        (folder / "update.log").write_text("Get:1 figlet\n")
        await _press(app, pilot, "install")
        await until(lambda: "Get:1 figlet" in update_text())
        assert log()[-1] == "arms-dedicated install-extras banner"
        assert app.screen.query_one("#close", Button).disabled
        finish("E: No network\nARMS-UPDATE: failed\n")
        await until(lambda: error() == "No network")
        await settle()
        assert "could not be installed" in update_text()
        await _press(app, pilot, "install")
        (folder / "extras").write_text("printing:\npublications:\nbanner:\n")
        finish("ARMS-UPDATE: done\n")
        await until(lambda: "restart the computer" in update_text().lower())
        await settle()
        assert log()[-1] == "arms-dedicated install-extras banner printing"
        check_buttons()
        await press("install")
        assert "isn't installed yet" in error()
        await press("restart")
        assert log()[-1] == "systemctl reboot"
        await press("close")
        assert app.screen.query("#overview")

        # Network settings are for administrators only.
        salt, password_hash = _auth.hash_password("secretpass")
        _db.create_user(app.conn, "bob", password_hash, salt)
        app.login(_db.get_user_by_username(app.conn, "bob"))
        await pilot.pause()
        await press("system")
        assert not app.screen.query_one("#network").display
        assert not app.screen.query_one("#updates").display
        assert not app.screen.query_one("#packages").display


def test_switches_show_their_state_as_text():
    """The Linux console can't show Textual's own Switch (see arms/toggle.py)."""
    from textual.widgets import Switch

    async def run():
        with tempfile.TemporaryDirectory() as tmp:
            app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
            async with app.run_test(size=(100, 50)) as pilot:
                app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
                await pilot.pause()

                def shown(switch):
                    return "".join(segment.text for segment in switch.render_line(0))

                for path in (["signin"], ["hand_receipts"], ["armorers", "add"]):
                    for button in path:
                        await _press(app, pilot, button)
                    switch = app.screen.query_one(Switch)
                    switch.focus()
                    for _ in range(2):
                        await pilot.pause()
                        assert ("[On ]" if switch.value else "[Off]") == shown(switch), path
                        await pilot.press("enter")
                    await _press(app, pilot, "cancel" if len(path) > 1 else "back")

    with _redirected_banner_path():
        asyncio.run(run())


# In a process of its own, because adapt_to_terminal() can't be undone.
_CONSOLE_SCRIPT = """
import asyncio, sys
from arms import console, db
from arms.app import ArmsApp

console.adapt_to_terminal()

async def run():
    app = ArmsApp(db_path=sys.argv[1])
    db.create_user(app.conn, "bob", "x", "x", is_admin=True)
    for n in range(40):
        db.create_weapon(app.conn, f"R{n}", f"W{n}", "M4")
    # Small, so that there are scrollbars.
    async with app.run_test(size=(80, 24)) as pilot:
        async def check(name):
            await pilot.pause()
            for strip in app.screen._compositor.render_strips():
                bad = set(strip.text) & set(sys.argv[2])
                assert not bad, (name, bad, strip.text)

        await check("login")
        app.login(db.get_user_by_username(app.conn, "bob"))
        await check("IDS reminder")
        await pilot.press("escape")
        await check("dashboard")
        for name in ("weapons", "signout", "signin", "maintenance", "branding"):
            app.screen.query_one("#" + name).press()
            await pilot.pause()
            app.notify("Hello")
            await check(name)
            for _ in range(8):
                await pilot.press("tab")
                await check(name)
            app.pop_screen()
            await pilot.pause()

asyncio.run(run())
"""


@pytest.mark.parametrize(
    "terminal, bad",
    [
        # What console fonts lack: partial blocks, round corners, the header's icon.
        ({"TERM": "linux"}, "▀▁▂▃▄▅▆▇▉▊▋▌▍▎▏▐▔▕▖▗▘▙▚▛▜▝▞▟╭╮╰╯⭘"),
        # On a dedicated system with i3.
        ({"TERM": "xterm-256color", "XTERM_VERSION": "XTerm(398)"}, "▊⭘"),
    ],
)
def test_console_characters(tmp_path, terminal, bad):
    """Textual draws boxes with characters that some terminals can't show well."""
    with _redirected_banner_path():
        result = subprocess.run(
            [sys.executable, "-c", _CONSOLE_SCRIPT, str(tmp_path / "arms_test.db"), bad],
            capture_output=True, text=True, cwd=Path(__file__).parent.parent,
            env={**{k: v for k, v in os.environ.items() if k != "XTERM_VERSION"}, **terminal},
        )
    assert result.returncode == 0, result.stdout + result.stderr


def test_empty_error_labels_are_invisible():
    async def run():
        with tempfile.TemporaryDirectory() as tmp:
            app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
            async with app.run_test(size=(100, 50)) as pilot:
                await pilot.pause()
                label = app.screen.query_one(".error", Label)
                assert label.background_colors[1] == label.parent.background_colors[1]

    with _redirected_banner_path():
        asyncio.run(run())


def test_two_sessions_cannot_change_the_same_weapon():
    """ARMS open on two accounts at once, with one showing an outdated list."""

    async def run():
        with tempfile.TemporaryDirectory() as tmp:
            app = ArmsApp(db_path=Path(tmp) / "arms_test.db")
            async with app.run_test(size=(100, 60)) as pilot:
                user = _db.get_user_by_username(app.conn, _add_user(app.conn))
                weapon = _db.create_weapon(app.conn, "R1", "W1", "M4A1")
                smith = _db.create_personnel(app.conn, "Smith")
                app.login(user)
                await pilot.pause()
                other = _db.connect(Path(tmp) / "arms_test.db")

                def signouts():
                    return app.conn.execute("SELECT * FROM signouts").fetchall()

                # The other session signs it out while this one still lists it.
                await _press(app, pilot, "signout")
                first = _db.open_signout(other, weapon, smith, user["id"], "2026-01-01", None, "", "")
                app.screen.query_one("#new_personnel", Input).value = "SGT Jones"
                app.screen._do_signout()
                await pilot.pause()
                assert len(signouts()) == 1
                assert len(_db.list_personnel(app.conn)) == 1, "no person without a sign-out"
                assert app.screen.query_one("#weapons_table", DataTable).row_count == 0
                with pytest.raises(_db.OutdatedError):
                    _db.open_signout(app.conn, weapon, smith, user["id"], "2026-01-01", None, "", "")
                with pytest.raises(_db.OutdatedError):
                    _db.open_service_record(app.conn, weapon, user["id"], "2026-01-01", "Broken", "")
                assert not app.conn.in_transaction

                # And signs it in: that must not be overwritten.
                await pilot.press("escape")
                await pilot.pause()
                await _press(app, pilot, "signin")
                _db.close_signout(other, first, user["id"], "2026-01-02", "Good", "theirs")
                app.screen._do_signin()
                await pilot.pause()
                [row] = signouts()
                assert (row["signed_in_at"], row["notes_in"]) == ("2026-01-02", "theirs")

                record = _db.open_service_record(other, weapon, user["id"], "2026-01-03", "Broken", "")
                _db.close_service_record(other, record, user["id"], "2026-01-04", "Fixed")
                with pytest.raises(_db.OutdatedError):
                    _db.close_service_record(app.conn, record, user["id"], "2026-01-05", "Other")
                assert _db.get_weapon(app.conn, weapon)["status"] == "in_arms_room"
                other.close()

    with _redirected_banner_path():
        asyncio.run(run())


def test_logs_out_when_idle(monkeypatch, tmp_path):
    from arms import app as _app_module

    clock = [1000.0]
    monkeypatch.setattr(_app_module, "_now", lambda: clock[0])

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:

            async def wait(seconds):
                clock[0] += seconds
                app._check_idle()
                await pilot.pause()
                await pilot.pause()

            def warnings():
                return [n for n in app._notifications if n.title == "Logging out soon"]

            async def log_in():
                app.login(_db.get_user_by_username(app.conn, "alice"))
                await pilot.pause()

            _add_user(app.conn)
            _db.create_weapon(app.conn, "R1", "W1", "M4A1")
            _db.create_personnel(app.conn, "Smith")
            await wait(10_000)
            assert not warnings(), "nobody is logged in yet"

            # A warning first; answering it changes nothing in the open form.
            await log_in()
            await _press(app, pilot, "signout")
            form = app.screen
            form.query_one("#notes", Input).value = "half filled in"
            form.query_one("#personnel", Select).value = 1
            form.query_one("#signout").focus()
            await wait(14 * 60)
            assert not warnings()
            await wait(45)
            assert warnings()
            await pilot.press("enter")  # on the Sign Out button
            await pilot.pause()
            assert not warnings()
            assert not app.conn.execute("SELECT 1 FROM signouts").fetchall(), "the key only answers the warning"
            assert form.query_one("#notes", Input).value == "half filled in"
            assert form.query_one("#personnel", Select).value == 1
            await wait(14 * 60)
            assert app.screen is form

            # Keys count as use, and then it logs out, from any depth.
            await pilot.press("tab")
            await wait(14 * 60)
            assert app.screen is form
            await wait(60)
            assert isinstance(app.screen, LoginScreen) and app.current_user is None
            assert "15 minutes" in str(app.screen.query_one(".stats").render())
            assert len(app.screen_stack) == 2
            assert not warnings()

            # A key pressed right after standby comes too late.
            await log_in()
            await _press(app, pilot, "armorers")
            await _press(app, pilot, "add")
            clock[0] += 3600
            await pilot.press("x")
            await pilot.pause()
            assert isinstance(app.screen, LoginScreen)
            assert app.screen.query_one("#username", Input).value == ""

            # Not while something is running, or while ARMS has to be restarted.
            await log_in()
            finish = asyncio.Event()
            worker = app.run_worker(finish.wait())
            await wait(3600)
            assert app.current_user is not None
            finish.set()
            await worker.wait()
            app.screen.must_stay_open = True
            await wait(3600)
            assert app.current_user is not None
            app.screen.must_stay_open = False

            # An administrator can change the time, or turn it off.
            await _press(app, pilot, "armorers")
            choice = app.screen.query_one("#idle_minutes", Select)
            for button in app.screen.query("#admin_actions Button"):  # at 80 columns
                assert button.parent.region.contains_region(button.region), f"{button.id} is cut off"
            assert choice.value == 15
            choice.value = 5
            await pilot.pause()
            assert _db.get_idle_minutes(app.conn) == app.idle_minutes == 5
            choice.value = 0
            await pilot.pause()
            await wait(100_000)
            assert app.current_user is not None
            app.logout()
            await pilot.pause()
            await log_in()
            assert app.idle_minutes == 0

            # From every screen.
            app.idle_minutes = 15
            names = [b.id for b in app.screen.query(".menu-grid Button") if b.id not in ("logout", "printers")]
            for name in names:
                await _press(app, pilot, name)
                await app.workers.wait_for_complete()
                assert len(app.screen_stack) == 3, name
                await wait(3600)
                assert isinstance(app.screen, LoginScreen), name
                await log_in()
                app.idle_minutes = 15

            _db.set_user_admin(app.conn, 1, False)
            await log_in()
            await _press(app, pilot, "armorers")
            assert not app.screen.query_one("#idle_row").display

    with _redirected_banner_path():
        asyncio.run(run())


def _pdf(text: str) -> bytes:
    return b"%PDF-1.4\n% " + text.encode() + b"\n%%EOF\n"


_DATA = Path(__file__).parent / "data"


def _xfa_pdf(template: bytes, datasets: bytes = b"") -> bytes:
    """A PDF holding an XFA form as Designer saves dynamic ones: no real pages."""
    import zlib

    objects = [
        b"<< /Type /Catalog /NeedsRendering true /Pages 2 0 R /AcroForm << /XFA [(template) 3 0 R"
        + (b" (datasets) 4 0 R" if datasets else b"")
        + b"] >> >>",
        b"<< /Type /Pages /Count 1 /Kids [] >>",
    ]
    for stream in [template] + ([datasets] if datasets else []):
        packed = zlib.compress(stream)
        objects.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n%s\nendstream" % (len(packed), packed))
    out = bytearray(b"%PDF-1.7\n")
    for number, body in enumerate(objects, start=1):
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    return bytes(out + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n")


def _pdf_pages(data: bytes) -> list[bytes]:
    """The content of each page of a PDF that arms.pdf wrote."""
    import re

    return re.findall(rb"stream\n(.*?)\nendstream", data, re.S)


def _buttons_on_screen(app):
    for button in app.screen.query(Button):
        if button.display:
            assert app.screen.region.contains_region(button.region), f"{button.id} is off screen"


def test_documents(monkeypatch, tmp_path):
    """Import, print and delete other PDFs, on an 80x24 terminal."""
    monkeypatch.delenv("ARMS_DEDICATED", raising=False)
    (tmp_path / "cups").mkdir()
    source = tmp_path / "source"
    source.mkdir()
    (source / "SOP.pdf").write_bytes(_pdf("sop"))
    (source / "notes.txt").write_text("not a PDF")

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:

            async def press(button_id):
                await _press(app, pilot, button_id)
                await app.workers.wait_for_complete()
                await pilot.pause()

            def error(label_id):
                return str(app.screen.query_one(f"#{label_id}", Label).render())

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            await press("documents")
            screen = app.screen
            _buttons_on_screen(app)
            await press("print_document")
            assert "Import one first" in error("documents_error")

            async def import_file(path, expect_error=""):
                await press("import_document")
                assert not app.screen.query("#usb_import"), "only dedicated systems open drives"
                _buttons_on_screen(app)
                app.screen.query_one("#import_path", Input).value = str(path)
                await press("import_file")
                if expect_error:
                    assert expect_error in error("import_error")
                    await press("cancel")
                assert app.screen is screen

            await import_file(source / "notes.txt", "isn't a PDF")
            await import_file(source / "missing.pdf", "There's no file")
            await import_file(source, "is a folder")
            await import_file(source / "SOP.pdf")
            await import_file(source / "SOP.pdf")  # a second copy, not a replaced one
            folder = tmp_path / "documents"
            assert sorted(p.name for p in folder.iterdir()) == ["SOP-2.pdf", "SOP.pdf"]
            table = screen.query_one("#documents_table", DataTable)
            assert table.row_count == 2

            # Printed as it is, with the remembered double-sided setting.
            table.move_cursor(row=[k.value for k in table.rows].index("SOP.pdf"))
            await press("print_document")
            _buttons_on_screen(app)
            assert app.screen.query_one("#pdf_path", Input).value.endswith(f"SOP-{_db.now_str()}.pdf")
            assert app.screen.query("#first_page"), "offered when the page count can't be told"
            await press("print")
            assert app.screen is screen
            assert (tmp_path / "cups" / "job.pdf").read_bytes() == _pdf("sop")
            assert "sides=one-sided" in (tmp_path / "cups" / "args").read_text()

            # Only the first page of one with several; a one-page one doesn't offer it.
            def pdf_with_pages(count):
                return b"%PDF-1.4\n2 0 obj << /Type /Pages /Count " + str(count).encode() + b" /Kids [] >> endobj\n"

            (source / "Three.pdf").write_bytes(pdf_with_pages(3))
            (source / "One.pdf").write_bytes(pdf_with_pages(1))
            await import_file(source / "Three.pdf")
            await import_file(source / "One.pdf")

            async def print_document(name, first_page=None):
                table.move_cursor(row=[k.value for k in table.rows].index(name))
                await press("print_document")
                _buttons_on_screen(app)
                if first_page is None:
                    assert not app.screen.query("#first_page")
                else:
                    app.screen.query_one("#first_page", Switch).value = first_page
                await press("print")
                assert app.screen is screen

            await print_document("Three.pdf", True)
            assert "page-ranges=1" in (tmp_path / "cups" / "args").read_text()
            assert (tmp_path / "cups" / "job.pdf").read_bytes() == pdf_with_pages(3), "CUPS leaves the rest out"
            await print_document("Three.pdf", False)
            assert "page-ranges" not in (tmp_path / "cups" / "args").read_text()
            await print_document("One.pdf")
            assert "page-ranges" not in (tmp_path / "cups" / "args").read_text()
            await press("print_document")
            assert "(3 pages)" not in str(app.screen.query_one(".stats", Static).render())
            await press("cancel")
            table.move_cursor(row=[k.value for k in table.rows].index("Three.pdf"))
            await press("print_document")
            assert "(3 pages)" in str(app.screen.query_one(".stats", Static).render())
            await press("cancel")

            # Several copies, by Enter in the box; none isn't a number of copies.
            args = tmp_path / "cups" / "args"
            assert "-n " not in args.read_text()
            for name in ("Three.pdf", "One.pdf"):
                table.move_cursor(row=[k.value for k in table.rows].index(name))
                await press("print_document")
                _buttons_on_screen(app)
                box = app.screen.query_one("#copies", Input)
                assert box.value == "1"
                assert box.region.right < app.screen.query_one(".form-box").region.right
                args.unlink()
                for bad in ("", "0"):
                    box.value = bad
                    await press("print")
                    assert "from 1 to 99" in error("print_error") and not args.exists()
                box.value = "12"
                box.focus()
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()
                assert app.screen is screen
                assert "-n 12 -o collate=true" in args.read_text()

            for name in ("Three.pdf", "One.pdf"):
                (folder / name).unlink()
            screen._reload()

            # A form only Adobe Reader can draw: saved, but not printed.
            adobe_form = (
                b"%PDF-1.7\n1 0 obj << /Type /Catalog /NeedsRendering true /Pages 2 0 R >> endobj\n"
                b"2 0 obj << /Type /Pages /Count 1 /Kids [] >> endobj\n"
            )
            (source / "DA Form 2062.pdf").write_bytes(adobe_form)
            await import_file(source / "DA Form 2062.pdf")
            row = [k.value for k in table.rows].index("DA Form 2062.pdf")
            assert table.get_row_at(row)[1] == "Adobe only"
            assert table.get_row_at([k.value for k in table.rows].index("SOP.pdf"))[1] == "?"
            table.move_cursor(row=row)
            (tmp_path / "cups" / "args").unlink()
            await press("print_document")
            await app.workers.wait_for_complete()
            await pilot.pause()
            _buttons_on_screen(app)
            assert "only opens in Adobe Reader" in str(app.screen.query_one(".stats", Static).render())
            assert app.screen.query_one("#print", Button).disabled and not app.screen.query("#first_page")
            app.screen.query_one("#print", Button).disabled = False  # even if it were pressed
            await press("print")
            assert not (tmp_path / "cups" / "args").exists()
            app.screen.query_one("#pdf_path", Input).value = str(tmp_path / "saved.pdf")
            await press("save_pdf")
            assert app.screen is screen and (tmp_path / "saved.pdf").read_bytes() == adobe_form
            (folder / "DA Form 2062.pdf").unlink()
            screen._reload()

            # One that ARMS draws itself: Print sends that, saving keeps the original.
            xfa_form = _xfa_pdf((_DATA / "xfa-form.xml").read_bytes())
            (source / "DA Form 3161.pdf").write_bytes(xfa_form)
            await import_file(source / "DA Form 3161.pdf")
            row = [k.value for k in table.rows].index("DA Form 3161.pdf")
            assert table.get_row_at(row)[1] == "2"
            table.move_cursor(row=row)
            await press("print_document")
            await app.workers.wait_for_complete()
            await pilot.pause()
            _buttons_on_screen(app)
            heading = str(app.screen.query_one(".stats", Static).render())
            assert "(2 pages)" in heading and "ARMS draws itself" in heading
            app.screen.query_one("#first_page", Switch).value = True
            await press("print")
            assert app.screen is screen
            job = (tmp_path / "cups" / "job.pdf").read_bytes()
            assert job.startswith(b"%PDF") and b"(HAND RECEIPT) Tj" in job
            assert "page-ranges=1" in (tmp_path / "cups" / "args").read_text()
            await press("print_document")
            app.screen.query_one("#pdf_path", Input).value = str(tmp_path / "saved-3161.pdf")
            await press("save_pdf")
            assert app.screen is screen and (tmp_path / "saved-3161.pdf").read_bytes() == xfa_form
            (folder / "DA Form 3161.pdf").unlink()
            screen._reload()

            # Someone else deleted it meanwhile.
            (folder / "SOP.pdf").unlink()
            table.move_cursor(row=[k.value for k in table.rows].index("SOP.pdf"))
            await press("print_document")
            assert "isn't there any more" in error("documents_error")
            assert table.row_count == 1

            # Renaming: never onto another document, and the cursor stays on it.
            (folder / "Other.pdf").write_bytes(_pdf("other"))
            await press("rename_document")
            assert app.screen.query_one("#new_name", Input).value == "SOP-2"

            async def rename(name, expect_error=""):
                app.screen.query_one("#new_name", Input).value = name
                await press("rename")
                if expect_error:
                    assert expect_error in error("rename_error")
                else:
                    assert app.screen is screen

            await rename("  .pdf ", "Enter a name")
            await rename("Other", "already a document named Other.pdf")
            await rename("Range/Qual SOP")
            assert sorted(p.name for p in folder.iterdir()) == ["Other.pdf", "Range-Qual SOP.pdf"]
            assert (folder / "Range-Qual SOP.pdf").read_bytes() == _pdf("sop")
            assert table.coordinate_to_cell_key((table.cursor_row, 0)).row_key.value == "Range-Qual SOP.pdf"
            await press("rename_document")
            await rename("range-qual sop.PDF")  # only the case
            assert sorted(p.name for p in folder.iterdir()) == ["Other.pdf", "range-qual sop.pdf"]
            await press("rename_document")
            await press("cancel")
            assert app.screen is screen
            (folder / "Other.pdf").unlink()
            await pilot.pause()

            await press("delete_document")
            await press("cancel")
            assert (folder / "range-qual sop.pdf").exists()
            await press("delete_document")
            await press("confirm")
            assert not list(folder.iterdir()) and table.row_count == 0

    with _redirected_banner_path(), _fake_cups(tmp_path / "cups"):
        asyncio.run(run())


def _fake_pdftotext(folder: Path, monkeypatch):
    """A stand-in whose "text" of a PDF is everything after its first line."""
    folder.mkdir()
    (folder / "pdftotext").write_text(
        '#!/bin/sh\n[ "$1 $2 $3 $5" = "-q -enc UTF-8 -" ] || exit 99\n'
        'if grep -q BROKEN "$4"; then exit 1; fi\ntail -n +2 "$4"\n'
    )
    (folder / "pdftotext").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


def test_publication_text(monkeypatch, tmp_path):
    from arms import publications

    _fake_pdftotext(tmp_path / "bin", monkeypatch)
    path = tmp_path / "AR.pdf"

    def pages(text):
        path.write_text("%PDF-1.4\n" + text)
        return publications.pages(path)

    # Paragraphs become one line, but not headings, items or table cells.
    assert pages(
        "Chapter 4\nPhysical security of arms\n\n"
        "a. Commanders will make sure that the arms room is\ninventoried at the change of custody \u2013 see\nAR 190\u201311.\n"
        "b. Short.\x1b[31m\n\fSecond page\n\f"
    ) == [
        "Chapter 4\nPhysical security of arms\n\n"
        "a. Commanders will make sure that the arms room is inventoried at the change of custody - see AR 190-11.\n"
        "b. Short.[31m",
        "Second page",
    ]
    text = "keys and\nlocks, KEYS AND LOCKS (a+)"
    assert publications.find(text, " keys  and locks") == [(0, 14), (16, 30)]
    assert publications.find(text, "(a+)") and not publications.find(text, "  ")
    assert publications.find("AR 190-11", "190\u201311")
    # A hyphen at the end of a line gets lost.
    assert publications.find("the twoperson rule, Two- person", "two-person") == [(4, 13), (20, 31)]
    assert publications.find("a - b", "-") == [(2, 4)]
    for text, problem in (("\f\f", "probably a scan"), ("BROKEN", "Could not read the text")):
        with pytest.raises(publications.PublicationError, match=problem):
            pages(text)
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    with pytest.raises(publications.PublicationError, match="poppler"):
        pages("changed")


def _fake_figlet(folder: Path, monkeypatch):
    """A stand-in that "draws" the font's name, the width and the text."""
    for name in ("fonts/banner.flf", "fonts/standard.flf", "fonts/utf8.flc", "more/Zeta.tlf", "more/banner.flf"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).touch()
    monkeypatch.setattr(_branding, "PYFIGLET_FONTS", str(folder / "more").lstrip("/"))
    (folder / "figlet").write_text(
        f'#!/bin/sh\nif [ "$1" = -I2 ]; then echo "{folder}/fonts"; exit; fi\n'
        '[ "$1 $2 $4" = "-c -w -f" ] || exit 99\n'
        'text=$(cat)\ncase $text in FAIL) echo "bad [font]" >&2; exit 1;; NONE) echo "   "; exit;; esac\n'
        'printf "      \\n    [%s] %s  \\n      %s\\n   \\n" "$(basename "$5")" "$3" "$text"\n'
    )
    (folder / "figlet").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


def test_big_text_banner(monkeypatch, tmp_path):
    """Make a banner with figlet, on an 80x24 terminal."""
    _fake_figlet(tmp_path / "bin", monkeypatch)
    assert list(_branding.figlet_fonts().items()) == [
        ("banner", tmp_path / "bin/fonts/banner.flf"),  # figlet's own, not the other one
        ("standard", tmp_path / "bin/fonts/standard.flf"),
        ("Zeta", tmp_path / "bin/more/Zeta.tlf"),
    ]

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:

            async def settle():
                await pilot.pause()
                await app.workers.wait_for_complete()
                await pilot.pause()

            def shown(name):
                return str(app.screen.query_one(name, Static).content)

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            await pilot.click("#branding")
            await settle()
            editor = app.screen.query_one("#banner_text", TextArea)
            editor.text = "OLD"
            await pilot.press("alt+t")
            await settle()
            for button in ("#use", "#cancel"):
                assert app.screen.region.contains_region(app.screen.query_one(button).region)

            await pilot.press("alt+u")
            await settle()
            assert "Type some text" in shown("#figlet_status")
            # The preview follows both the text and the font, from the text box.
            await pilot.press("A", "space", "1")
            await settle()
            assert shown("#figlet_preview") == "[standard.flf] 76\n  A 1"
            assert shown("#figlet_status") == (
                "17 columns wide, 2 lines high.\nRecommended for this terminal: up to 76 x 7."
            )
            await pilot.press("pagedown")
            await settle()
            assert shown("#figlet_preview") == "[Zeta.tlf] 76\n  A 1"
            await pilot.press("pageup", "pageup")
            await settle()
            assert shown("#figlet_preview") == "[banner.flf] 76\n  A 1"

            # Enter starts a new line, and Up goes back to the one before.
            await pilot.press("enter", "C", "O", "up", "end", "2")
            await settle()
            assert shown("#figlet_preview") == "    [banner.flf] 76\n      A 12\nCO"

            for text, message in (("FAIL", "figlet failed: bad [font]"), ("NONE", "doesn't have these")):
                app.screen.query_one("#figlet_text", TextArea).text = text
                await settle()
                assert message in shown("#figlet_status") and not shown("#figlet_preview")
                await pilot.press("alt+u")
                await settle()
                assert message in shown("#figlet_status")

            # Used right after typing, before the preview has caught up.
            app.screen.query_one("#figlet_text", TextArea).text = "B CO"
            await pilot.press("alt+u")
            await settle()
            assert editor.text == "[banner.flf] 76\n  B CO"
            assert not _branding.get_banner_path().exists(), "only Save may change the banner"
            for name in ("#save", "#status"):
                assert app.screen.query_one(".panel").region.contains_region(app.screen.query_one(name).region)
            editor.focus()
            await pilot.press("ctrl+z")
            assert editor.text == "OLD"
            await pilot.press("ctrl+y", "alt+s")
            await pilot.pause()
            assert _branding.get_banner() == "[banner.flf] 76\n  B CO"

            await pilot.press("alt+t")
            await settle()
            await pilot.press("X", "escape")
            await settle()
            assert editor.text == "[banner.flf] 76\n  B CO"

            monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
            await pilot.press("alt+t")
            await settle()
            assert "install the figlet package" in shown("#figlet_status")
            await pilot.press("X", "pagedown", "alt+u", "alt+c")
            await settle()
            assert app.screen.query("#banner_text")

    with _redirected_banner_path():
        asyncio.run(run())


def test_recommended_banner_size(monkeypatch, tmp_path):
    """The largest recommended banner isn't wrapped, and leaves Log In visible."""
    _fake_figlet(tmp_path / "bin", monkeypatch)

    async def run(columns, rows):
        width, height = _branding.max_size(columns, rows)
        for extra in (0, 1):
            _branding.set_custom_banner("\n".join(["#" * width] * (height + extra)))
            app = ArmsApp(db_path=tmp_path / "arms_test.db")
            async with app.run_test(size=(columns, rows)) as pilot:
                app.push_screen(LoginScreen())
                await pilot.pause()
                assert app.screen.query_one(".banner").size.height == height + extra
                visible = app.screen.region.contains_region(app.screen.query_one("#login").region)
                assert visible == (not extra)

    async def branding_screen():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:
            from arms.screens.branding import BrandingScreen

            def size():
                return str(app.screen.query_one("#banner_size", Static).content)

            app.push_screen(BrandingScreen())
            await pilot.pause()
            assert size() == "Recommended for this terminal: up to 76 x 7."
            app.screen.query_one("#banner_text", TextArea).text = "12345\n123\n"
            await pilot.pause()
            assert size().startswith("5 columns wide, 2 lines high.\n")
            await pilot.resize_terminal(120, 40)
            await pilot.pause()
            assert size().endswith("up to 116 x 23.")

            await pilot.press("alt+t")
            await pilot.pause()
            app.screen.query_one("#figlet_text", TextArea).text = "A"
            await pilot.resize_terminal(100, 30)
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert "] 96" in str(app.screen.query_one("#figlet_preview", Static).content)
            assert "up to 96 x 13." in str(app.screen.query_one("#figlet_status", Static).content)

    with _redirected_banner_path():
        asyncio.run(branding_screen())
        for size in ((80, 24), (120, 40)):
            asyncio.run(run(*size))


def test_big_text_with_the_real_figlet():
    import shutil

    if not shutil.which("figlet"):
        pytest.skip("figlet isn't installed")
    standard = _branding.figlet_fonts()[_branding.DEFAULT_FONT]
    art = _branding.draw_text("-A CO \u00c9", standard, 76)
    lines = art.split("\n")
    assert 5 <= len(lines) <= 6 and any(not line.startswith(" ") for line in lines)
    two = _branding.draw_text("B CO\n1-23 IN", standard, 76).split("\n")
    assert len(two) > 10 and max(map(len, two)) < 40
    # Too long for one line: it wraps instead of getting wider.
    lines = _branding.draw_text("Headquarters and Headquarters Company", standard, 76).split("\n")
    assert len(lines) > 10 and max(map(len, lines)) <= 76


def test_publication_text_from_a_real_pdf(tmp_path):
    import shutil

    from arms import publications
    from arms.pdf import PDF

    if not shutil.which("pdftotext"):
        pytest.skip("pdftotext isn't installed")
    pdf = PDF("AR 190-11")
    for number in (1, 2):
        pdf.add_page()
        pdf.text(72, 700, f"Arms storage, part {number}", 12)
    (tmp_path / "AR.pdf").write_bytes(pdf.to_bytes())
    assert publications.pages(tmp_path / "AR.pdf") == ["Arms storage, part 1", "Arms storage, part 2"]


def test_publications(monkeypatch, tmp_path):
    """Import, read, search and print regulations, on an 80x24 terminal."""
    monkeypatch.delenv("ARMS_DEDICATED", raising=False)
    _fake_pdftotext(tmp_path / "bin", monkeypatch)
    (tmp_path / "cups").mkdir()
    source = tmp_path / "source"
    source.mkdir()
    long_page = "\n\n".join(f"Paragraph {n} [b]." for n in range(60)) + "\n\nThe key custodian"
    (source / "AR 190-11.pdf").write_text(f"%PDF-1.4\nTitle page\n\f{long_page}\n\fKey control, and key\ncustodian again\n\f")
    (source / "AR 710-2.pdf").write_text("%PDF-1.4\nSupply policy\n\f")
    (source / "Scan.pdf").write_text("%PDF-1.4\n\f")

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:

            async def settle():
                await app.workers.wait_for_complete()
                await pilot.pause()
                await pilot.pause()

            async def press(button_id):
                await _press(app, pilot, button_id)
                await settle()

            async def enter(box, text):
                app.screen.query_one(box, Input).value = text
                app.screen.query_one(box, Input).focus()
                await pilot.press("enter")
                await settle()

            def text_of(selector):
                return str(app.screen.query_one(selector).render())

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            _buttons_on_screen(app)
            await press("publications")
            screen = app.screen
            await press("read_publication")
            assert "no publication here" in text_of("#documents_error")
            for name in ("AR 190-11", "AR 710-2", "Scan"):
                await press("import_document")
                app.screen.query_one("#import_path", Input).value = str(source / f"{name}.pdf")
                await press("import_file")
            assert app.screen is screen
            assert len(list((tmp_path / "publications").iterdir())) == 3
            assert not (tmp_path / "documents").exists(), "kept apart from the documents"
            _buttons_on_screen(app)
            table = screen.query_one("#documents_table", DataTable)

            # Reading: Page Down goes through a page, then on to the next.
            table.move_cursor(row=0)
            table.focus()
            await pilot.press("enter")
            await settle()
            _buttons_on_screen(app)
            page = app.screen.query_one("#page")
            assert app.focused is page and page.size.height >= 14
            assert "page 1 of 3" in text_of("#reader_status") and text_of("#page_text") == "Title page"
            await pilot.press("pagedown")
            await settle()
            assert "page 2 of 3" in text_of("#reader_status") and page.scroll_offset.y == 0
            assert "Paragraph 0 [b]." in text_of("#page_text")
            await pilot.press("pagedown")
            await settle()
            assert "page 2 of 3" in text_of("#reader_status") and page.scroll_offset.y > 0
            await pilot.press("right", "right")
            await settle()
            assert "page 3 of 3" in text_of("#reader_status")
            await pilot.press("pageup")
            await settle()
            assert "page 2 of 3" in text_of("#reader_status")
            assert page.scroll_offset.y == page.max_scroll_y > 0
            await enter("#go_to", "9")
            assert "no page 9" in text_of("#reader_status")
            await enter("#go_to", "1")
            assert "page 1 of 3" in text_of("#reader_status")

            # Find goes from match to match, over line breaks, and around.
            await enter("#find", "KEY custodian")
            assert "page 2 of 3" in text_of("#reader_status")
            assert page.scroll_offset.y > 90, "scrolled to the match"
            await pilot.press("enter")
            await settle()
            assert "page 3 of 3" in text_of("#reader_status")
            await pilot.press("enter")
            await settle()
            assert "page 2 of 3  (from the start again)" in text_of("#reader_status")
            await enter("#find", "howitzer")
            assert "Not found" in text_of("#reader_status")

            # Printing suggests the page being read.
            await press("print_publication")
            _buttons_on_screen(app)
            assert app.screen.query_one("#pages", Input).value == "2"
            args = tmp_path / "cups" / "args"
            for bad in ("3-1", "2,1", "0", "1-", ","):
                app.screen.query_one("#pages", Input).value = bad
                await press("print")
                assert text_of("#print_error") and not args.exists(), bad
            app.screen.query_one("#pages", Input).value = "1, 2-3"
            await press("print")
            assert "page-ranges=1,2-3" in args.read_text()
            await press("back")
            assert app.screen is screen
            await press("print_document")
            app.screen.query_one("#pages", Input).focus()
            await pilot.press("enter")
            await settle()
            assert app.screen is screen and "page-ranges" not in args.read_text()

            # Searching all of them says what it couldn't search.
            await enter("#search_text", "key custodian")
            _buttons_on_screen(app)
            results = app.screen.query_one("#search_results", DataTable)
            assert [results.get_row_at(row)[:3] for row in range(results.row_count)] == [
                ["AR 190-11", 2, 1], ["AR 190-11", 3, 1],
            ]  # fmt: skip
            assert "Found on 2 pages. Not searched: Scan.pdf" in text_of("#search_status")
            await pilot.press("down", "enter")
            await settle()
            assert "AR 190-11: page 3 of 3" in text_of("#reader_status")
            await pilot.press("escape")
            await enter("#search_again", "howitzer")
            assert "Not found. Not searched: Scan.pdf" in text_of("#search_status")
            await pilot.press("escape")
            await pilot.pause()

            table.move_cursor(row=2)
            await press("read_publication")
            assert "probably a scan" in text_of("#reader_status")
            for button_id in ("next", "previous"):
                await press(button_id)
            await enter("#find", "key")
            await press("back")
            await pilot.press("escape")
            assert app.screen.__class__.__name__ == "DashboardScreen"

    with _redirected_banner_path(), _fake_cups(tmp_path / "cups"):
        asyncio.run(run())


def test_document_names():
    from arms import documents

    assert documents.safe_name("../../etc/passwd") == "passwd.pdf"
    assert documents.safe_name("a\\b\x1b[31m.PDF") == "b-[31m.pdf"
    assert documents.safe_name(".hidden.pdf") == "hidden.pdf"
    assert documents.safe_name("...") == "document.pdf"


def test_adobe_only_forms(tmp_path):
    from arms import documents

    assert documents.adobe_only(b"%PDF-1.7 << /Type /Catalog /NeedsRendering true >>")
    assert not documents.adobe_only(b"%PDF-1.7 << /Type /Catalog /NeedsRendering false >>")
    assert not documents.adobe_only(_pdf("plain"))
    (tmp_path / "Form.pdf").write_bytes(b"%PDF-1.7 << /NeedsRendering true >>")
    (tmp_path / "SOP.pdf").write_bytes(_pdf("sop"))
    assert documents.import_message([tmp_path / "SOP.pdf"]) == "Imported SOP.pdf."
    assert documents.import_message([tmp_path / "SOP.pdf", tmp_path / "Form.pdf"]) == (
        "Imported 2 PDFs. Form.pdf only opens in Adobe Reader, and ARMS can't draw it, so ARMS can "
        "save it but not print it."
    )
    # One that ARMS draws: no warning.
    (tmp_path / "Drawn.pdf").write_bytes(_xfa_pdf((_DATA / "xfa-form.xml").read_bytes()))
    assert documents.import_message([tmp_path / "Drawn.pdf"]) == "Imported Drawn.pdf."
    found = documents.info(tmp_path / "Drawn.pdf")
    assert found.adobe_only and found.printable and found.pages == 2
    found = documents.info(tmp_path / "Form.pdf")
    assert found.adobe_only and not found.printable and found.pages is None


def test_aes():
    from arms.aes import AES

    # FIPS-197, appendix C
    plain = bytes.fromhex("00112233445566778899aabbccddeeff")
    for key, cipher in (
        ("000102030405060708090a0b0c0d0e0f", "69c4e0d86a7b0430d8cdb78070b4c55a"),
        ("000102030405060708090a0b0c0d0e0f1011121314151617", "dda97ca4864cdfe06eaf70a0ec0d7191"),
        ("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f", "8ea2b7ca516745bfeafc49904b496089"),
    ):
        aes = AES(bytes.fromhex(key))
        assert aes.encrypt_block(plain).hex() == cipher
        assert aes.decrypt_block(bytes.fromhex(cipher)) == plain
    # NIST SP 800-38A, F.2.1 (CBC-AES128), first two blocks
    aes = AES(bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c"))
    iv = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    plain = bytes.fromhex("6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51")
    cipher = bytes.fromhex("7649abac8119b246cee98e9b12e9197d5086cb9b507219ee95db113a917678b2")
    assert aes.encrypt_cbc(plain, iv) == cipher and aes.decrypt_cbc(cipher, iv) == plain


def test_xfa_encrypted_forms():
    """Encrypted by qpdf, not by ARMS: see tests/data/README.md."""
    from arms import pdf_read

    for name in ("rc4-128", "aes-128", "aes-256"):
        template = pdf_read.xfa_template((_DATA / f"xfa-{name}.pdf").read_bytes())
        assert template.startswith(b"<template") and b"SECRET FORM" in template, name
    with pytest.raises(pdf_read.PDFReadError, match="password"):
        pdf_read.xfa_template((_DATA / "xfa-password.pdf").read_bytes())
    assert pdf_read.xfa_template(_pdf("plain")) is None


def test_xfa_text_layout():
    """Line breaks and positions that Adobe's Designer cached in the Army's
    own forms, for text it laid out."""
    import xml.etree.ElementTree as ET

    from arms import xfa

    def lines(xml, width, height):
        draw = ET.fromstring(xml)
        form = xfa._Form.__new__(xfa._Form)
        form.ids = {}
        text = form.text(draw, width)
        top = {"middle": (height - text.height) / 2, "bottom": height - text.height}.get(
            text.lines[0].para.v_align, 0
        )
        out = []
        for line in text.lines:
            para = line.para
            room = width - para.margin_left - para.margin_right - line.indent
            left = para.margin_left + line.indent + {"center": max(0, room - line.width) / 2}.get(para.h_align, 0)
            out.append(("".join(t for t, _ in line.segments), round(left, 2), round(top + line.ascent, 2)))
            top += line.height
        return out

    # DA 2404: wrapped exactly at the box's width, 1.2 em apart.
    assert lines(
        '<draw><value><text>ALL INSPECTIONS AND EQUIPMENT CONDITIONS RECORDED ON THIS FORM HAVE BEEN '
        "DETERMINED \u2029 IN ACCORDANCE WITH DIAGNOSTIC PROCEDURES AND STANDARDS IN THE TM CITED "
        'HEREON.</text></value><para vAlign="middle" hAlign="center"/><font posture="italic" '
        'typeface="Arial" size="8pt" weight="bold"/></draw>',
        406.243, 17.6,
    ) == [  # fmt: skip
        ("ALL INSPECTIONS AND EQUIPMENT CONDITIONS RECORDED ON THIS FORM HAVE BEEN DETERMINED", 0, 6.32),
        (" IN ACCORDANCE WITH DIAGNOSTIC PROCEDURES AND STANDARDS IN THE TM CITED HEREON.", 11.56, 15.92),
    ]
    # DA 5513: a set line height, and a centred line a little too long.
    assert lines(
        '<draw><value><text>ISSUED BY \u2029(Printed Name/Signature)</text></value><para vAlign="middle" '
        'hAlign="center" lineHeight="8pt"/><font size="8pt" typeface="Arial"/></draw>',
        90.504, 18.864,
    ) == [("ISSUED BY", 23.91, 7.75), ("(Printed Name/Signature)", 0, 15.75)]
    # DA 2404: a space run breaks, and <p><br/></p> is one empty line.
    assert [line[0] for line in lines(
        '<draw><value><exData contentType="text/html"><body xmlns="http://www.w3.org/1999/xhtml">'
        '<p>STOCK NO.<span style="xfa-spacerun:yes">\u00a0</span><span style="font-style:italic">b.'
        '</span></p><p><br/></p><p>c.</p></body></exData></value><font size="8pt" typeface="Arial"/>'
        "</draw>",
        45.79, 30,
    )] == ["STOCK NO.", "b.", "", "c."]  # fmt: skip


def test_xfa_forms():
    from arms import pdf, xfa

    template = (_DATA / "xfa-form.xml").read_bytes()
    drawn = xfa.render(_xfa_pdf(template), "Hand receipt")
    first, second = _pdf_pages(drawn)
    assert b"/MediaBox [0 0 612.00 792.00]" in drawn
    assert b"(HAND RECEIPT) Tj" in first and b"(Page 1 of 2) Tj" in first
    assert b"(Add a row)" not in first, "buttons aren't printed"
    assert b" c " in first, "the frame has round corners"
    assert b"0.882 0.882 0.882 rg" in first, "the shaded box"
    families = list(pdf.FAMILIES)
    times = b"/F%d " % (1 + 4 * families.index("serif") + 1)  # bold Times
    assert times in first, "the note is in Times"
    assert b"(CONTINUED) Tj" in second and b"/F%d " % (1 + 4 * families.index("mono")) in second
    assert b"Page" not in second and b" c " not in second, "the second page area has no frame"
    # The rows repeat until the page is full: 7in left under the 2in top, at
    # 0.3in a row, makes 23 rows of two boxes, four edges each. CONTINUED
    # starts the next page anyway, so it isn't pushed off this one.
    assert first.count(b" 2 J ") == 4 * 2 * 23 + 4 + 4, "rows, the FROM box and the check box"
    # No more than the form allows, and a row that can't repeat stays as it is.
    limited = _pdf_pages(xfa.render(_xfa_pdf(template.replace(b'max="-1"', b'max="5"')), "x"))[0]
    assert limited.count(b" 2 J ") == 4 * 2 * 5 + 4 + 4
    fixed = _pdf_pages(xfa.render(_xfa_pdf(template.replace(b'max="-1"', b'max="2"')), "x"))[0]
    assert fixed.count(b" 2 J ") == 4 * 2 * 2 + 4 + 4
    # Something below the rows on the same page stays on it.
    below = template.replace(b'<breakBefore targetType="pageArea" target="Next"/>', b"")
    below_pages = _pdf_pages(xfa.render(_xfa_pdf(below), "x"))
    assert len(below_pages) == 1 and b"(CONTINUED) Tj" in below_pages[0]
    assert below_pages[0].count(b" 2 J ") == 4 * 2 * 20 + 4 + 4, "1in less room: 20 rows"

    # A radius alone doesn't round a corner: the Army's forms have square ones.
    square = xfa.render(_xfa_pdf(template.replace(b' join="round"', b"")), "Hand receipt")
    assert b" c " not in _pdf_pages(square)[0] and _pdf_pages(square)[0].count(b"1.00 w 2 J ") == 4

    blank = b'<xfa:datasets xmlns:xfa="http://www.xfa.org/schema/xfa-data/1.0/"><xfa:data><form1><Top><Issue>0</Issue><From/></Top></form1></xfa:data></xfa:datasets>'
    assert xfa.render(_xfa_pdf(template, blank), "Hand receipt") == drawn
    with pytest.raises(xfa.XFAError, match="filled in"):
        xfa.render(_xfa_pdf(template, blank.replace(b"<From/>", b"<From>A Co</From>")), "Hand receipt")
    with pytest.raises(xfa.XFAError, match="filled in"):
        xfa.render(_xfa_pdf(template, blank.replace(b"<Issue>0", b"<Issue>1")), "Hand receipt")
    with pytest.raises(xfa.XFAError, match="subformSet"):
        xfa.render(_xfa_pdf(template.replace(b"<subform name=\"Rows\"", b"<subformSet/><subform name=\"Rows\"")), "x")
    with pytest.raises(xfa.XFAError, match="no XFA form"):
        xfa.render(_pdf("plain"), "x")



def test_xfa_screen_columns():
    """A table column that only holds buttons for the screen goes, and its
    width goes to the widest column, with the headings above moving along."""
    import re

    from arms import pdf, xfa

    template = b"""<template xmlns="http://www.xfa.org/schema/xfa-template/3.3/"><subform name="f" layout="tb">
<pageSet><pageArea name="P"><contentArea x="1in" y="1in" w="6in" h="9in"/><medium stock="letter" short="8.5in" long="11in"/></pageArea></pageSet>
<subform name="Head" w="6in" h="1in">
<draw name="Rule" x="0in" y="0.5in" w="6in" h="0in"><value><line><edge/></line></value></draw>
<draw name="Gray" x="0in" y="0.5in" w="0.5in" h="0.5in"><value><rectangle><edge presence="hidden"/><fill><color value="200,200,200"/></fill></rectangle></value></draw>
<draw name="Heading" x="2in" y="0.6in" w="2in" h="12pt"><value><text>DESCRIPTION</text></value><font typeface="Arial" size="8pt"/><para hAlign="center"/></draw></subform>
<subform name="Rows" layout="table" columnWidths="0.5in 1in 4.5in">
<subform name="Row" layout="row"><occur max="1"/>
<field name="Add" relevant="-print"><ui><button/></ui><caption><value><text>+</text></value></caption></field>
<field name="Item" h="0.3in"><ui><textEdit/></ui><border><edge/></border></field>
<field name="Description" h="0.3in"><ui><textEdit/></ui><border><edge/></border></field></subform></subform></subform></template>"""
    drawn = xfa.render_template(template, "x")
    # Item starts at the margin (72), Description takes the 0.5in: 144 to 504.
    assert b"72.00 648.00 m 144.00 648.00 l S" in drawn
    assert b"144.00 648.00 m 504.00 648.00 l S" in drawn
    assert b" rg" not in drawn, "the gray box above the buttons went with them"
    # The heading keeps its 2in, centred where its centre went: 3in in the
    # description column becomes 1in + 1.5in * 5/4.5.
    x = float(re.search(rb"([\d.]+) [\d.]+ Td \(DESCRIPTION\)", drawn).group(1))
    width = pdf.text_width("DESCRIPTION", 8)
    assert abs(x + width / 2 - (72 + 72 * (1 + 1.5 * 5 / 4.5))) < 0.05
    # A form whose buttons print keeps the column.
    kept = xfa.render_template(template.replace(b' relevant="-print"', b""), "x")
    assert b"108.00 648.00 m 180.00 648.00 l S" in kept and b" rg" in kept

def test_page_count():
    import zlib

    from arms import documents, pdf

    made = pdf.PDF("Test")
    for _ in range(4):
        made.add_page()
    assert documents.page_count(made.to_bytes()) == 4
    # The top of the page tree, not a part of it, a dictionary inside it or bookmarks.
    tree = (
        b"%PDF-1.4\n2 0 obj << /Type /Pages /Kids [5 0 R] /Count 3 >> endobj\n"
        b"5 0 obj << /Count 2 /Parent 2 0 R /Type /Pages /Resources << /Count 99 >> >> endobj\n"
        b"9 0 obj << /Type /Outlines /Count 7 >> endobj\n"
    )
    assert documents.page_count(tree) == 3
    # Kept in a compressed object stream, as by newer programs.
    stream = zlib.compress(b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >> << /Type /Page /Parent 2 0 R >>")
    assert documents.page_count(
        b"%PDF-1.5\n7 0 obj << /Type /ObjStm /N 2 /First 9 /Filter /FlateDecode /Length "
        + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream\nendobj\n"
    ) == 2
    # Encrypted, or not a real PDF: can't be told.
    assert documents.page_count(b"%PDF-1.5\n7 0 obj << /Type /ObjStm /Length 5 >>\nstream\nxxxxx\nendstream") is None
    assert documents.page_count(b"%PDF-1.4 /Type /Pages") is None


def test_import_documents_from_usb(monkeypatch, tmp_path):
    """Browsing a drive and a phone, on an 80x24 terminal."""
    usb = tmp_path / "usb"

    async def run():
        phone = _FakePhone(tmp_path / "phones", monkeypatch)
        (usb / "Forms" / "Old").mkdir(parents=True)
        (usb / ".Trashes").mkdir()
        (usb / "SOP.PDF").write_bytes(_pdf("sop"))
        (usb / "notes.txt").write_text("not listed")
        (usb / "Forms" / "DA 2404.pdf").write_bytes(_pdf("2404"))
        (usb / "Forms" / "Old" / "DA 2062.pdf").write_bytes(_pdf("2062"))
        (usb / ".Trashes" / "old.pdf").write_bytes(_pdf("old"))
        (usb / "zz fake.pdf").write_text("not really")
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        folder = tmp_path / "documents"
        async with app.run_test(size=(80, 24)) as pilot:

            async def settle():
                for _ in range(3):
                    await pilot.pause()
                    await app.workers.wait_for_complete()
                await pilot.pause()

            async def press(button_id):
                await _press(app, pilot, button_id)
                await settle()

            async def key(*keys):
                await pilot.press(*keys)
                await settle()

            def log():
                return (tmp_path / "log").read_text().replace("run: -n /usr/bin/arms-dedicated ", "").splitlines()

            def error():
                return str(app.screen.query_one("#system_error", Label).render())

            def rows():
                table = app.screen.query_one("#browse_files", DataTable)
                return [str(table.get_row_at(i)[1]) for i in range(table.row_count)]

            def where():
                return str(app.screen.query_one("#browse_where", Label).render())

            async def open_dialog(drive):
                await press("import_document")
                await press("usb_import")
                app.screen.query_one("#drive", Select).value = drive
                await settle()

            async def open_row(name):
                app.screen.query_one("#browse_files", DataTable).move_cursor(row=rows().index(name))
                await key("enter")

            async def tick(name):
                app.screen.query_one("#browse_files", DataTable).move_cursor(row=rows().index(name))
                await key("space")

            def import_label():
                return str(app.screen.query_one("#import_pdfs", Button).label)

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            assert len(app.screen.query(".menu-grid Button")) == 20
            _buttons_on_screen(app)
            await press("documents")
            screen = app.screen
            await press("import_document")
            _buttons_on_screen(app)
            await press("usb_import")
            select = app.screen.query_one("#drive", Select)
            assert [value for _, value in select._options if isinstance(value, str)] == ["sdc1", "1-2:1.0"]
            assert not app.screen.query_one("#browse_files").display
            select.value = "sdc1"
            await settle()
            _buttons_on_screen(app)

            # Mounted while browsing; folders first, only folders and PDFs.
            assert log()[-1] == "usb-mount sdc1"
            assert where() == "STICK (4G, sdc1): /"
            assert rows() == ["Forms/", "SOP.PDF", "zz fake.pdf"]
            await tick("SOP.PDF")
            await open_row("Forms/")
            assert where() == "STICK (4G, sdc1): /Forms"
            assert rows() == ["../  (up a folder)", "Old/", "DA 2404.pdf"]
            await tick("DA 2404.pdf")
            await tick("Old/")  # opens it, instead of ticking it
            assert rows() == ["../  (up a folder)", "DA 2062.pdf"]
            assert import_label() == "Import (2)", "ticks in other folders count"
            await key("backspace")
            table = app.screen.query_one("#browse_files", DataTable)
            assert rows()[table.cursor_row] == "Old/", "back on the folder it came from"
            assert table.get_row_at(2)[0] == "*", "still ticked"
            await open_row("../  (up a folder)")
            assert where().endswith(": /") and rows()[table.cursor_row] == "Forms/"
            await key("backspace")  # already at the top
            assert where().endswith(": /")
            await tick("zz fake.pdf")
            assert import_label() == "Import (3)"

            # Not a PDF after all: nothing is imported, and it stays open.
            await press("import_pdfs")
            assert "zz fake.pdf isn't a PDF" in error() and log()[-1] == "usb-mount sdc1"
            assert not list(folder.iterdir()), "all or nothing"
            await tick("zz fake.pdf")
            await press("import_pdfs")
            assert app.screen is screen, error()
            assert sorted(p.name for p in folder.iterdir()) == ["DA 2404.pdf", "SOP.pdf"]
            assert (folder / "SOP.pdf").read_bytes() == _pdf("sop")
            assert log()[-2:] == ["usb-mount sdc1", "usb-unmount"]

            # Cancel and Look Again unmount it too.
            await open_dialog("sdc1")
            await press("look_again")
            assert log()[-1] == "usb-unmount"
            app.screen.query_one("#drive", Select).value = "sdc1"
            await settle()
            await press("cancel")
            assert log()[-1] == "usb-unmount" and app.screen.query("#import_path")
            await press("cancel")

            # A phone: its folders, from the top.
            phone.files.update({"orders.pdf": _pdf("orders"), "photo.jpg": b"jpg", "x/../SOP.pdf": _pdf("phone")})
            phone.tree = {500: (0xFFFFFFFF, "Documents", None), 501: (500, "Range card.pdf", _pdf("range"))}
            await open_dialog("1-2:1.0")
            assert "phone-access" in log() and "usb-mount" not in log()[-1]
            assert where() == "Google Pixel 9 (phone): /"
            assert rows() == ["DCIM/", "Documents/", "Download/"]
            await open_row("Download/")
            assert rows() == ["../  (up a folder)", "orders.pdf", "x/../SOP.pdf"]
            await tick("orders.pdf")
            await key("backspace")
            await open_row("Documents/")
            assert where().endswith(": /Documents")
            await tick("Range card.pdf")
            await press("import_pdfs")
            assert app.screen is screen
            assert (folder / "orders.pdf").read_bytes() == _pdf("orders")
            assert (folder / "Range card.pdf").read_bytes() == _pdf("range")

            # Just the highlighted one; its odd name stays in the documents folder.
            await open_dialog("1-2:1.0")
            await open_row("Download/")
            app.screen.query_one("#browse_files", DataTable).move_cursor(row=rows().index("x/../SOP.pdf"))
            await press("import_pdfs")
            assert (folder / "SOP-2.pdf").read_bytes() == _pdf("phone")
            assert screen.query_one("#documents_table", DataTable).row_count == 5

            # A file that changed on the phone since it was listed.
            await open_dialog("1-2:1.0")
            await open_row("Download/")
            await tick("orders.pdf")
            phone.files["orders.pdf"] = _pdf("new orders")
            await press("import_pdfs")
            assert "orders.pdf changed on the phone" in error()

            # With an SD card, both storages; an empty folder; a locked phone.
            phone.sd_card = True
            await press("look_again")
            app.screen.query_one("#drive", Select).value = "1-2:1.0"
            await settle()
            assert rows() == ["Internal shared storage/", "SD card/"]
            await open_row("SD card/")
            assert rows() == ["../  (up a folder)"] and "no folders or PDFs here" in error()
            phone.locked = True
            await press("look_again")
            app.screen.query_one("#drive", Select).value = "1-2:1.0"
            await settle()
            assert "Unlock the phone" in error()
            await press("cancel")
            await press("cancel")
            assert app.screen is screen

            # Logging out (as when idle) closes the dialogs without Cancel: still unmounted.
            await open_dialog("sdc1")
            assert log()[-1] == "usb-mount sdc1"
            app.logout()
            for _ in range(100):
                if log()[-1] == "usb-unmount":
                    break
                await asyncio.sleep(0.05)
            assert log()[-1] == "usb-unmount"

    with _redirected_banner_path(), _fake_system(tmp_path, monkeypatch):
        asyncio.run(run())


def test_browse_for_documents(monkeypatch, tmp_path):
    """Import... > Browse... on a computer that isn't a dedicated system, on an
    80x24 terminal."""
    from arms.screens import file_browser

    monkeypatch.delenv("ARMS_DEDICATED", raising=False)
    source = tmp_path / "media" / "STICK"
    (source / "Forms" / "Old").mkdir(parents=True)
    (source / ".hidden").mkdir()
    (source / "Locked").mkdir()
    (source / "SOP.pdf").write_bytes(_pdf("sop"))
    (source / "notes.txt").write_text("not listed")
    (source / "fake.pdf").write_text("not really")
    (source / "Forms" / "DA 2404.pdf").write_bytes(_pdf("2404"))
    (source / "Forms" / "Old" / "DA 2062.pdf").write_bytes(_pdf("2062"))
    (source / "Shortcut").symlink_to(source / "Forms")
    (source / "broken.pdf").symlink_to(source / "missing.pdf")
    # Never the developer's own /media.
    monkeypatch.setattr(file_browser, "start_folder", lambda: source)

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        folder = tmp_path / "documents"
        async with app.run_test(size=(80, 24)) as pilot:

            async def press(button_id):
                await _press(app, pilot, button_id)
                await pilot.pause()

            async def key(*keys):
                await pilot.press(*keys)
                await pilot.pause()

            def rows():
                table = app.screen.query_one("#browse_files", DataTable)
                return [str(table.get_row_at(i)[1]) for i in range(table.row_count)]

            def highlighted():
                table = app.screen.query_one("#browse_files", DataTable)
                return rows()[table.cursor_row]

            def where():
                return str(app.screen.query_one("#browse_where", Label).render())

            def error():
                return str(app.screen.query_one("#browse_error", Label).render())

            async def go(name, *keys):
                app.screen.query_one("#browse_files", DataTable).move_cursor(row=rows().index(name))
                await key(*keys)

            async def browse(typed=""):
                await press("import_document")
                app.screen.query_one("#import_path", Input).value = typed
                await press("browse")

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            await press("documents")
            screen = app.screen
            await press("import_document")
            assert app.focused.id == "browse" and not app.screen.query("#usb_import")
            _buttons_on_screen(app)
            await press("browse")
            _buttons_on_screen(app)

            # Folders first (a link to one too), then PDFs; no hidden or broken ones.
            assert where() == str(source)
            assert rows() == ["../  (up a folder)", "Forms/", "Locked/", "Shortcut/", "fake.pdf", "SOP.pdf"]
            await go("SOP.pdf", "space")
            await go("Forms/", "enter")
            assert where() == str(source / "Forms")
            await go("DA 2404.pdf", "space")
            await go("Old/", "enter")
            await go("DA 2062.pdf", "space")
            await key("backspace")
            assert highlighted() == "Old/"
            await key("backspace")
            assert where() == str(source) and highlighted() == "Forms/"
            await key("backspace")
            assert where() == str(source.parent) and highlighted() == "STICK/"
            await go("STICK/", "enter")
            if os.geteuid() != 0:  # root can open anything
                (source / "Locked").chmod(0)
                try:
                    await go("Locked/", "enter")
                    assert "Could not open" in error() and where() == str(source)
                finally:
                    (source / "Locked").chmod(0o755)
            await go("fake.pdf", "space")
            assert str(app.screen.query_one("#import_pdfs", Button).label) == "Import (4)"
            await press("import_pdfs")
            assert "fake.pdf isn't a PDF" in error() and not list(folder.iterdir()), "all or nothing"
            await go("fake.pdf", "space")
            await press("import_pdfs")
            assert app.screen is screen, "closes both dialogs"
            assert sorted(p.name for p in folder.iterdir()) == ["DA 2062.pdf", "DA 2404.pdf", "SOP.pdf"]

            # From a typed file name: its folder, then the highlighted PDF.
            await browse(str(source / "Forms" / "DA 2404.pdf"))
            assert where() == str(source / "Forms")
            await go("Old/")
            await press("import_pdfs")
            assert "Tick the PDFs" in error()
            await go("DA 2404.pdf")
            await press("import_pdfs")
            assert app.screen is screen
            assert (folder / "DA 2404-2.pdf").read_bytes() == _pdf("2404")

            # Through a link; Cancel goes back to the Import dialog.
            await browse(str(source / "Shortcut"))
            assert where() == str(source / "Shortcut") and "DA 2404.pdf" in rows()
            await press("cancel")
            assert app.screen.query("#import_path")
            await press("cancel")
            assert app.screen is screen

    with _redirected_banner_path():
        asyncio.run(run())


def test_ids_reminder(monkeypatch, tmp_path):
    from arms.screens.dashboard import DashboardScreen
    from arms.screens.ids_reminder import IDSReminderModal

    today = ["2027-01-04"]
    monkeypatch.setattr(_db, "ids_test_due", _ids_test_due)
    monkeypatch.setattr(_db, "now_str", lambda: today[0])

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:

            async def reminded(username, date):
                """Log in, and leave the reminder open if there is one."""
                if app.current_user:
                    app.logout()
                    await pilot.pause()
                today[0] = date
                await _login(app, pilot, username, "secretpass")
                await pilot.pause()
                assert app.current_user["username"] == username
                assert isinstance(app.screen, (DashboardScreen, IDSReminderModal))
                return isinstance(app.screen, IDSReminderModal)

            for name in ("alice", "bob"):
                salt, hashed = _auth.hash_password("secretpass")
                _db.create_user(app.conn, name, hashed, salt)
            app.switch_screen(LoginScreen())
            await pilot.pause()

            # Logging out without an answer changes nothing.
            assert await reminded("alice", "2027-01-04")
            assert "January 2027" in str(app.screen.query_one(".stats").render())
            for button in app.screen.query("Button"):
                assert app.screen.region.contains_region(button.region)
            assert await reminded("alice", "2027-01-04")

            # Snoozing lasts until the next day, for that armorer only. A stray
            # Enter snoozes rather than dismisses.
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, DashboardScreen)
            assert not await reminded("alice", "2027-01-04")
            assert await reminded("bob", "2027-01-04")
            await pilot.press("escape")
            assert not await reminded("bob", "2027-01-04")
            assert await reminded("alice", "2027-01-05")

            # Dismissing lasts until the next month, for everyone.
            await pilot.press("alt+d")
            await pilot.pause()
            assert isinstance(app.screen, DashboardScreen)
            assert not await reminded("alice", "2027-01-31")
            assert not await reminded("bob", "2027-01-31")
            assert await reminded("bob", "2027-02-01")

            # Still open when the next month starts: that month isn't dismissed.
            today[0] = "2027-03-01"
            await _press(app, pilot, "dismiss")
            assert await reminded("alice", "2027-03-01")

    with _redirected_banner_path():
        asyncio.run(run())


def _made_up_checklist(folder: Path, monkeypatch):
    """Nothing of the real one may be in here: this repository is public."""
    import hashlib

    from arms import compliance

    monkeypatch.setattr(compliance, "DATA", folder / "compliance.dat")
    monkeypatch.setattr(compliance, "_opened", None)
    publications = folder / "publications"
    publications.mkdir()
    wanted, listed = [], {}
    for name in ("AR 190-11", "AR 190-13"):
        data = f"%PDF-1.4\nCover of {name}\n\f1-1. Tea\na. The kettle is descaled\n\f".encode()
        # Any name will do, as they can be renamed in ARMS.
        (publications / f"{name} renamed.pdf").write_bytes(data)
        checksum = hashlib.sha256(data).hexdigest()
        wanted.append(compliance.Document(name, "1 May 2020", len(data), checksum))
        listed[name.removeprefix("AR ")] = [name, len(data), checksum]
    listed["9-9"] = ["AR 9-9", 5, "0" * 64]
    monkeypatch.setattr(compliance, "DOCUMENTS", tuple(wanted))

    def item(title, references, fix, now=False):
        return dict(title=title, check=f"{title}?", when="Daily", applies="", now=now, references=references, fix=fix)

    kettle = "{190-11|1-1a|2|kettle is descaled}"
    data = {
        "publications": listed,
        "sections": [
            {"title": "Tea", "intro": "About [b] tea.", "items": [
                item("Kettle clean", [kettle], [f"Descale it {kettle}.", "See {#Cups counted}."], now=True),
                item("Leaves dry", [kettle, "{9-9|2-2|1|dry}"], ["Dry them."]),
            ]},
            {"title": "Cups", "intro": "", "items": [item("Cups counted", [kettle], ["Count them."])]},
        ],
        "guides": [{"title": "Spills", "print": True, "blocks": [
            ["heading", "First"], ["text", f"Mop {kettle}."], ["steps", ["Stop", "Mop"]], ["list", ["Dry"]],
            ["table", [["Spill", "Tool"], ["Small", "Cloth"]]],
        ]}, {"title": "Biscuits", "blocks": [["text", "Not about shortcomings."]]}],
    }  # fmt: skip
    compliance.write(publications, data, compliance.DATA)
    return data, publications


def test_compliance_encryption(monkeypatch, tmp_path):
    from arms import compliance

    data, folder = _made_up_checklist(tmp_path, monkeypatch)
    for size in (0, 1, 15, 16, 17, 1000):
        sealed = compliance.seal(b"key", b"x" * size, "a")
        assert compliance.unseal(b"key", sealed, "a") == b"x" * size
        changed = sealed[:20] + bytes([sealed[20] ^ 1]) + sealed[21:]
        for wrong in ((b"kez", sealed, "a"), (b"key", sealed, "b"), (b"key", changed, "a"), (b"key", b"", "a")):
            with pytest.raises(ValueError):
                compliance.unseal(*wrong)

    checklist = compliance.unlock(folder)
    assert [item.number for item in checklist.items] == ["1.1", "1.2", "2.1"]
    assert checklist.text(checklist.items[0].fix[0]) == "Descale it [AR 190-11, 1-1a, p. 2]."
    assert checklist.text(checklist.items[0].fix[1]) == "See 2.1."

    # What's public (the checksums) isn't enough to open it.
    key = compliance.document_key(folder)
    checksums = [bytes.fromhex(document.sha256) for document in compliance.DOCUMENTS]
    for guess in (*checksums, b"".join(checksums), compliance._hash(b"ARMS compliance checklist", b"".join(checksums))):
        assert guess != key
        with pytest.raises(ValueError):
            compliance.unseal(guess, compliance.DATA.read_bytes(), "checklist")

    # One changed byte, of the same size, locks it again, though it was open.
    path = folder / "AR 190-13 renamed.pdf"
    original = path.read_bytes()
    path.write_bytes(original.replace(b"Tea", b"Tee"))
    with pytest.raises(compliance.Locked, match="AR 190-13 of 1 May 2020: AR 190-13 renamed.pdf is a different"):
        compliance.unlock(folder)
    assert compliance._opened is None
    path.unlink()
    with pytest.raises(compliance.Locked, match="AR 190-13 of 1 May 2020: not there"):
        compliance.unlock(folder)
    path.write_bytes(original)
    compliance.unlock(folder)
    compliance.DATA.write_bytes(b"damaged")
    monkeypatch.setattr(compliance, "_opened", None)
    with pytest.raises(compliance.Locked, match="Reinstall"):
        compliance.unlock(folder)


def test_shipped_compliance_checklist():
    """Encrypted, and packaged."""
    import zlib

    from arms import compliance

    data = compliance.DATA.read_bytes()
    assert len(data) > 10000 and len(data) % 16 == 0
    assert len(zlib.compress(data, 9)) >= len(data), "it isn't encrypted"
    assert compliance.DATA.name in (Path(__file__).parent.parent / "pyproject.toml").read_text()


def test_compliance_screen(monkeypatch, tmp_path):
    """Check, note, read and lock, on an 80x24 terminal."""
    from arms import compliance
    from arms.screens.compliance import ComplianceScreen, GuideScreen, ItemScreen
    from arms.screens.publications import ReaderScreen

    monkeypatch.delenv("ARMS_DEDICATED", raising=False)
    _fake_pdftotext(tmp_path / "bin", monkeypatch)
    _, folder = _made_up_checklist(tmp_path, monkeypatch)
    locked_away = tmp_path / "AR.pdf"
    needed = folder / "AR 190-11 renamed.pdf"

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24), notifications=True) as pilot:

            async def settle():
                await app.workers.wait_for_complete()
                await pilot.pause()
                await pilot.pause()

            async def press(button_id):
                await _press(app, pilot, button_id)
                await settle()

            async def key(*keys):
                await pilot.press(*keys)
                await settle()

            def text_of(selector):
                return str(app.screen.query_one(selector).render())

            def shown():
                area = app.screen.query_one("#compliance_text")
                return "\n".join(strip.text for strip in area.render_lines(area.region.reset_offset))

            def rows():
                table = app.screen.query_one("#compliance_table", DataTable)
                return [[str(cell) for cell in table.get_row_at(i)] for i in range(table.row_count)]

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await settle()
            needed.rename(locked_away)
            await press("compliance")
            screen = app.screen
            assert "AR 190-11 of 1 May 2020: not there." in text_of("#compliance_status")
            assert rows() == [] and [b.id for b in screen.query(Button) if b.display] == ["back"]
            await press("back")
            locked_away.rename(needed)

            await press("compliance")
            screen = app.screen
            assert isinstance(screen, ComplianceScreen)
            _buttons_on_screen(app)
            assert "3 checks: 0 GO, 0 NO-GO, 0 N/A, 3 to do" in text_of("#compliance_status")
            assert len(rows()) == 3

            await key("enter")
            assert isinstance(app.screen, ItemScreen)
            _buttons_on_screen(app)
            assert "Kettle clean?" in shown() and "NOW:" in shown() and "About [b] tea." in shown()
            app.screen.query_one("#note", Input).value = "Limescale [b]"
            await key("alt+o")
            # Stays, to show how to fix it.
            assert "NO-GO (alice, " in text_of("#compliance_heading") and "Descale it" in shown()
            await key("alt+r")  # only one reference, so no list
            assert isinstance(app.screen, ReaderScreen) and app.screen.page == 2
            assert "page 2 of 2" in text_of("#reader_status")
            await key("escape")
            await key("alt+x", "alt+g")
            assert "Cups counted?" in shown(), "GO goes to the next one"
            await key("alt+v")
            assert "GO (alice, " in text_of("#compliance_heading")
            await key("alt+r", "down", "enter")
            assert isinstance(app.screen, ItemScreen), "AR 9-9 isn't there"
            assert any("AR 9-9" in notification.message for notification in app._notifications)

            # A note is kept without a result, and by leaving.
            await key("alt+x")
            app.screen.query_one("#note", Input).value = "Later"
            await key("escape")
            assert app.screen is screen
            assert [row[2:] for row in rows()] == [["[b]NO-GO[/b]", "", "Limescale \\[b]"], ["GO", "", ""], ["", "", "Later"]]
            assert screen.query_one("#compliance_table", DataTable).cursor_row == 2
            await press("show")
            assert [row[0] for row in rows()] == ["2.1"]
            await press("show")
            assert [row[0] for row in rows()] == ["1.1"]
            await press("show")

            # Neither the database nor its size gives anything away.
            marks = _db.list_compliance_marks(app.conn)
            assert len(marks) == 3 and len({len(data) for data in marks.values()}) == 1
            stored = b"".join(path.read_bytes() for path in tmp_path.glob("arms_test.db*"))
            for word in (b"Limescale", b"NO-GO", b"Kettle"):
                assert word not in stored

            await press("guides")
            await key("enter")
            assert isinstance(app.screen, GuideScreen)
            _buttons_on_screen(app)
            assert "Mop [AR 190-11, 1-1a, p. 2]." in shown() and "2. Mop" in shown() and "Cloth" in shown()
            await key("escape")

            # Taking a document away locks what's open, and saves nothing.
            await key("enter")
            needed.rename(locked_away)
            await key("alt+n")
            assert app.screen is screen and rows() == []
            assert "not there" in text_of("#compliance_status")
            assert _db.list_compliance_marks(app.conn) == marks
            locked_away.rename(needed)
            await press("back")
            await press("compliance")
            assert "1 GO, 1 NO-GO, 0 N/A, 1 to do" in text_of("#compliance_status")

            await press("start_over")
            await press("cancel")
            assert len(_db.list_compliance_marks(app.conn)) == 3
            await press("start_over")
            await press("confirm")
            assert _db.list_compliance_marks(app.conn) == {}
            assert "3 to do" in text_of("#compliance_status")

    with _redirected_banner_path():
        asyncio.run(run())


def test_signout_warns_without_weapons_card(tmp_path):
    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24), notifications=True) as pilot:
            conn = app.conn
            smith = _db.create_personnel(conn, "Smith", "CPT")
            jones = _db.create_personnel(conn, "Jones", "SGT")
            weapons = [_db.create_weapon(conn, f"R{n}", f"W{n}", "M4") for n in range(5)]
            for weapon in weapons[:2]:
                _db.assign_personnel(conn, weapon, smith)
            app.login(_db.get_user_by_username(conn, _add_user(conn)))
            await pilot.pause()
            await _press(app, pilot, "signout")
            await pilot.pause()
            screen = app.screen
            table = screen.query_one("#weapons_table", DataTable)
            select = screen.query_one("#personnel")
            typed = screen.query_one("#new_personnel", Input)

            def warned():
                return screen.query_one("#card_warning").display

            async def signout():
                """Returns the message it shows."""
                await _press(app, pilot, "signout")
                await pilot.pause()
                return list(app._notifications)[-1]

            assert select.value == smith and not warned(), "no cards are recorded at all"

            _db.issue_weapon_card(conn, weapons[0], smith, "2026-01-01")
            screen.on_screen_resume()
            await pilot.pause()
            assert not warned()
            table.focus()
            await pilot.press("down")
            await pilot.pause()
            assert select.value == smith and warned(), "the same person, but another weapon"
            await pilot.press("up")
            await pilot.pause()
            assert not warned()
            select.value = jones
            await pilot.pause()
            assert warned(), "Smith's card isn't for Jones"
            select.clear()
            await pilot.pause()
            assert not warned(), "nobody is picked"
            for text, expected in (("smi", False), ("cpt smith", False), ("sgt jones", True), ("PVT New", True)):
                typed.value = text
                await pilot.pause()
                assert warned() == expected, text

            # It never stops a sign-out.
            message = await signout()
            assert message.severity == "warning" and "no record of their weapons card" in message.message
            assert _db.get_weapon(conn, weapons[0])["status"] == "signed_out"
            _db.issue_weapon_card(conn, weapons[1], smith, "2026-01-01")
            screen.on_screen_resume()
            await pilot.pause()
            assert select.value == smith and not warned()
            message = await signout()
            assert message.severity == "information" and "card" not in message.message
            assert _db.get_weapon(conn, weapons[1])["status"] == "signed_out"

    with _redirected_banner_path():
        asyncio.run(run())


def _drawn_text(pdf: bytes) -> str:
    """What arms/pdf.py drew, a line for each piece of text."""
    found = re.findall(rb"Td \((.*?)\) Tj", pdf)
    return "\n".join(re.sub(rb"\\(.)", rb"\1", text).decode("cp1252") for text in found)


def test_print_shortcomings(monkeypatch, tmp_path):
    from arms import compliance, compliance_report
    from arms.compliance import Mark
    from arms.screens.compliance import ComplianceScreen, PrintShortcomingsModal

    monkeypatch.delenv("ARMS_DEDICATED", raising=False)
    data, folder = _made_up_checklist(tmp_path, monkeypatch)
    cups = tmp_path / "cups"
    cups.mkdir()

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24), notifications=True) as pilot:

            async def press(button_id):
                await _press(app, pilot, button_id)
                await app.workers.wait_for_complete()
                await pilot.pause()
                await pilot.pause()

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            checklist = compliance.unlock(folder)
            kettle, leaves, cups_counted = checklist.items
            await press("compliance")
            _buttons_on_screen(app)
            await press("print_shortcomings")
            assert isinstance(app.screen, ComplianceScreen), "nothing is NO-GO"
            assert "nothing to print" in list(app._notifications)[-1].message

            checklist.set_mark(app.conn, kettle, Mark("NO-GO", "Limescale (thick) [b]", "alice", "2026-01-02"))
            checklist.set_mark(app.conn, leaves, Mark("GO", "Secretly damp", "alice", "2026-01-02"))
            await press("print_shortcomings")
            screen = app.screen
            assert isinstance(screen, PrintShortcomingsModal)
            _buttons_on_screen(app)
            assert screen.query_one("#print_guides").value, "on until it's turned off"
            await press("print")
            assert isinstance(app.screen, ComplianceScreen)
            text = _drawn_text((cups / "job.pdf").read_bytes())
            for expected in (
                "1 of 3 checks is NO-GO. Not in this list: 1 not checked yet.", "1.1 Kettle clean - NO-GO, fix NOW",
                "About [b] tea.", "Limescale (thick) [b]", "Kettle clean?", "AR 190-11, 1-1a, p. 2",
                "Descale it [AR 190-11, 1-1a, p. 2].", 'See 2.1 "Cups counted".', "Marked by alice on 2026-01-02",
                "Guide: Spills", "Mop [AR 190-11, 1-1a, p. 2].", "Cloth", compliance_report.WARNING, "Page 1 of 1",
            ):  # fmt: skip
                assert expected in text.split("\n"), expected
            for unexpected in ("Leaves", "damp", "Biscuits"):
                assert unexpected not in text
            # The print queue doesn't say what it is.
            args = (cups / "args").read_text()
            assert "Checklist" in args and "hortcoming" not in args

            # Without the guides, which is remembered.
            await press("print_shortcomings")
            app.screen.query_one("#print_guides").value = False
            await pilot.pause()
            await press("cancel")
            await press("print_shortcomings")
            assert not app.screen.query_one("#print_guides").value
            target = tmp_path / "list.pdf"
            app.screen.query_one("#pdf_path", Input).value = str(target)
            await press("save_pdf")
            text = _drawn_text(target.read_bytes())
            assert "Descale it" in text and "Spills" not in text

            # Locked while the dialog is open: nothing is printed or saved.
            await press("print_shortcomings")
            (cups / "job.pdf").unlink()
            target.unlink()
            app.screen.query_one("#pdf_path", Input).value = str(target)
            document = next(folder.glob("AR 190-13*"))
            document.rename(tmp_path / "away.pdf")
            for button in ("print", "save_pdf"):
                app.screen.query_one("#print_error", Label).update("")
                await press(button)
                assert "locked" in str(app.screen.query_one("#print_error").render())
                assert not (cups / "job.pdf").exists() and not target.exists()
            (tmp_path / "away.pdf").rename(document)

            # However long it gets, all of it is printed.
            words = [f"word{number}" for number in range(3000)]
            data["sections"][1]["items"][0]["fix"] = [" ".join(words)]
            data["guides"][0]["blocks"][-1][1] += [[f"row{number}", "x " * 200] for number in range(40)]
            compliance.write(folder, data, compliance.DATA)
            monkeypatch.setattr(compliance, "_opened", None)
            checklist = compliance.unlock(folder)
            checklist.set_mark(app.conn, cups_counted, Mark("NO-GO"))
            drawn = _drawn_text(compliance_report.build_pdf(app.conn, checklist)).split()
            assert [word for word in drawn if word.startswith("word")] == words
            assert [word for word in drawn if word.startswith("row")] == [f"row{number}" for number in range(40)]

    with _redirected_banner_path(), _fake_cups(cups):
        asyncio.run(run())


def test_compliance_due_dates(monkeypatch, tmp_path):
    """Checks on a schedule are to do again once they're overdue."""
    from arms import compliance
    from arms.compliance import Mark
    from arms.screens.compliance import ItemScreen

    assert compliance.add_months("2026-01-31", 1) == "2026-02-28"
    assert compliance.add_months("2023-11-30", 3) == "2024-02-29"
    assert compliance.add_months("2026-12-15", 60) == "2031-12-15"
    assert compliance.add_months("2026-06-30", 6) == "2026-12-30"

    monkeypatch.delenv("ARMS_DEDICATED", raising=False)
    data, folder = _made_up_checklist(tmp_path, monkeypatch)
    data["sections"][0]["items"][0]["every"] = 1
    data["sections"][1]["items"][0]["every"] = 6
    compliance.write(folder, data, compliance.DATA)
    today = ["2026-03-10"]
    monkeypatch.setattr(_db, "now_str", lambda: today[0])

    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24), notifications=True) as pilot:

            async def press(button_id):
                await _press(app, pilot, button_id)
                await pilot.pause()

            async def key(*keys):
                await pilot.press(*keys)
                await pilot.pause()
                await pilot.pause()

            def text_of(selector):
                return str(app.screen.query_one(selector).render())

            def results():
                table = app.screen.query_one("#compliance_table", DataTable)
                return [[str(cell) for cell in table.get_row_at(i)][2:4] for i in range(table.row_count)]

            def mark_of(item):
                return checklist.marks(app.conn).get(item.id)

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            app.current_user = {**dict(app.current_user), "username": "a-long-username"}
            app.screen._refresh_summary()
            await pilot.pause()
            assert "Overdue" not in text_of("#summary"), "never checked isn't overdue"
            checklist = compliance.unlock(folder)
            kettle, leaves, cups = checklist.items

            await press("compliance")
            await key("enter")
            assert isinstance(app.screen, ItemScreen)
            _buttons_on_screen(app)
            done = app.screen.query_one("#done", Input)
            assert done.display and done.value == "2026-03-10"
            for wrong in ("2026-03-11", "yesterday", ""):
                done.value = wrong
                await key("alt+g")
                assert mark_of(kettle) is None and app.focused is done
            done.value = "2026-02-10"
            await key("enter")
            assert mark_of(kettle) is None and app.focused.id == "mark_go"
            await key("alt+g")
            assert mark_of(kettle).done == "2026-02-10"
            assert not done.display, "the next one isn't on a schedule"
            await key("alt+g", "alt+g", "escape")
            assert results() == [["GO", "2026-03-10"], ["GO", ""], ["GO", "2026-09-10"]]

            # Due today isn't overdue, but the next day it is.
            await press("back")
            assert "Overdue" not in text_of("#summary")
            today[0] = "2026-03-11"
            await press("compliance")
            assert results()[0] == ["[b]OVERDUE[/b]", "2026-03-10"]
            assert "2 GO, 0 NO-GO, 0 N/A, 1 to do (1 overdue)" in text_of("#compliance_status")
            await press("show")
            assert len(results()) == 1
            await press("back")
            assert "Overdue checks: 1" in text_of("#summary")

            # With overdue sign-outs as well, it still fits on one line.
            person = _db.create_personnel(app.conn, "Smith")
            for number in range(12):
                weapon = _db.create_weapon(app.conn, "R1", f"W{number}", "M4")
                _db.open_signout(app.conn, weapon, person, 1, "2026-01-01", "2026-01-02", "", "")
            app.screen._refresh_summary()
            await pilot.pause()
            assert "Overdue: 12 sign-outs, 1 check" in text_of("#summary")
            # The totals below it take two lines at this width.
            assert app.screen.query_one("#summary").content_size.height == 3
            _buttons_on_screen(app)

            # A changed note doesn't renew it. Doing it again does.
            await press("compliance")
            await key("enter")
            assert "OVERDUE" in text_of("#compliance_heading")
            app.screen.query_one("#note", Input).value = "Ask Bob"
            app.screen.query_one("#done", Input).value = "2026-03-01"
            await key("alt+x")
            assert any("Only GO" in notification.message for notification in app._notifications)
            assert mark_of(kettle).done == "2026-02-10" and mark_of(kettle).note == "Ask Bob"
            await key("alt+v", "alt+g", "escape")
            assert results()[0] == ["GO", "2026-04-11"]

            # What has to be fixed, or doesn't apply, isn't due.
            await key("alt+b")
            today[0] = "2030-01-01"
            checklist.set_mark(app.conn, cups, Mark("NO-GO", done="2026-03-10"))
            checklist.set_mark(app.conn, kettle, Mark("N/A", done="2026-03-10"))
            assert checklist.count_overdue(app.conn) == 0
            # Results from before 'done' was added count from the day they were marked.
            checklist.set_mark(app.conn, kettle, Mark("GO", by="alice", at="2026-03-10"))
            assert compliance.due(kettle, mark_of(kettle)) == "2026-04-10"

            # Starting over keeps the dates.
            await press("compliance")
            await press("start_over")
            await press("confirm")
            assert "0 GO, 0 NO-GO, 0 N/A, 3 to do (2 overdue)" in text_of("#compliance_status")
            assert [mark_of(item) for item in (kettle, leaves, cups)] == [
                Mark(done="2026-03-10"), None, Mark(done="2026-03-10")
            ]  # fmt: skip
            await key("enter", "alt+l", "escape")
            assert mark_of(kettle) is None, "Clear takes the date as well"

            await press("back")
            next(folder.glob("AR 190-13*")).unlink()
            app.screen._refresh_summary()
            assert "check" not in text_of("#summary"), "not without the documents"

    with _redirected_banner_path():
        asyncio.run(run())


def test_every_button_has_a_shortcut():
    """Each has one letter marked, that no other button on its screen has."""
    screens = 0
    for path in sorted((Path(__file__).parent.parent / "arms" / "screens").glob("*.py")):
        for cls in ast.walk(ast.parse(path.read_text())):
            if not isinstance(cls, ast.ClassDef):
                continue
            letters = {}
            for call in ast.walk(cls):
                if not isinstance(call, ast.Call) or getattr(call.func, "id", "") != "Button":
                    continue
                if not isinstance(call.args[0], ast.Constant):
                    continue  # given by whoever opens the dialog
                label = call.args[0].value
                assert label.count("&") == 1, f"{path.name}: {label!r} needs one &"
                letter = label.partition("&")[2][:1].lower()
                assert letter.isalnum(), f"{path.name}: {label!r}"
                assert letter not in letters, f"{path.name}: {label!r} and {letters[letter]!r}"
                letters[letter] = label
            screens += bool(letters)
    assert screens > 30


def test_button_shortcuts(tmp_path):
    async def run():
        app = ArmsApp(db_path=tmp_path / "arms_test.db")
        async with app.run_test(size=(80, 24)) as pilot:

            async def press(key):
                await pilot.press(key)
                await pilot.pause()
                # Letters shown underlined must be the ones that work.
                buttons = [b for b in app.screen.query(Button) if b in app.screen.focus_chain]
                for button in buttons:
                    [span] = button.label.spans
                    assert button.label.plain[span.start : span.end].lower() == button.shortcut
                    assert "underline" in str(span.style)
                shortcuts = [b.shortcut for b in buttons]
                assert len(set(shortcuts)) == len(shortcuts)

            app.login(_db.get_user_by_username(app.conn, _add_user(app.conn)))
            await pilot.pause()
            dashboard = app.screen
            person = _db.create_personnel(app.conn, "Jones")

            # The Dashboard has nowhere to type, so the letter is enough there.
            await press("p")
            assert app.screen.__class__.__name__ == "PersonnelScreen"
            box = app.screen.query_one("FilterInput", Input)
            box.focus()
            await press("b")
            assert box.value == "b" and app.screen is not dashboard, "typed, as it's a text box"
            box.value = ""
            await press("alt+d")
            assert box.value == "", "not typed as well"
            assert _db.get_personnel(app.conn, person)["active"] == 0
            # The button is another one now, with another letter.
            await press("alt+s")
            await press("alt+d")
            assert _db.get_personnel(app.conn, person)["active"] == 0
            await press("alt+shift+r")  # as with Caps Lock
            assert _db.get_personnel(app.conn, person)["active"] == 1

            # Only the dialog on top answers.
            await press("alt+a")
            assert app.screen.__class__.__name__ == "AddPersonnelModal"
            await press("alt+b")
            assert app.screen.__class__.__name__ == "AddPersonnelModal"
            app.screen.query_one("#full_name", Input).focus()
            app.post_message(events.Key("alt+x", "x"))  # with its letter, as terminals send it
            await pilot.pause()
            assert app.screen.query_one("#full_name", Input).value == "", "not typed, without a button for it"
            await press("alt+c")
            await press("alt+b")
            assert app.screen is dashboard

            # A disabled button stays off.
            app.screen.query_one("#weapons", Button).disabled = True
            await press("w")
            assert app.screen is dashboard
            await press("3")
            assert app.screen.__class__.__name__ == "WeaponCardsScreen"
            await press("alt+b")
            await press("alt+l")
            assert app.current_user is None

    with _redirected_banner_path():
        asyncio.run(run())


def test_alt_keys_reach_the_buttons(monkeypatch):
    """However the terminal sends them. Textual takes Escape and B for
    Ctrl+Left, and what Konsole sends for just B."""
    from textual import _ansi_sequences
    from textual._xterm_parser import XTermParser

    from arms import console

    def keys(sequence):
        parser = XTermParser()
        return [e.key for e in (*parser.feed(sequence), *parser.feed(""))]

    # Put back afterwards.
    monkeypatch.setattr(XTermParser, "_parse_extended_key", XTermParser._parse_extended_key)
    table = dict(_ansi_sequences.ANSI_SEQUENCES_KEYS)
    try:
        console._free_alt_keys()
        console._keep_alt()
        for key in "abcdefghijklmnopqrstuvwxyz23":
            code = ord(key)
            assert keys(f"\x1b{key}") == [f"alt+{key}"]
            assert keys(f"\x1b[{code};3u") == [f"alt+{key}"]
            assert keys(f"\x1b[{code};3;{code}u") == [f"alt+{key}"], "Konsole"
            assert keys(f"\x1b[{code};1;{code}u") == [key], "without Alt"
        assert keys("\x1b[114;4;82u") == ["alt+shift+r"]
        assert keys("\x1b[114;67;82u") == ["alt+r"], "with Caps Lock"
        assert keys("\x1b[113;3;64u") == ["at"], "Alt that types another character still does"
    finally:
        _ansi_sequences.ANSI_SEQUENCES_KEYS.update(table)

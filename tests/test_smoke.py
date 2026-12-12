"""End-to-end smoke test: drives the real TUI through every screen via Textual's Pilot.

There's no unit-test layer here on purpose - this exercises the actual
ArmsApp (same code path as a real user) to catch navigation/layout bugs
that unit tests on db.py alone would miss. See CLAUDE.md's "Known layout
gotcha" section for why app.run_test() uses a generous terminal size.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from textual.widgets import DataTable, Input, Select

from arms.app import ArmsApp


def test_full_workflow():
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

            # Dashboard -> Items -> Add Item
            await pilot.click("#items")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#serial", Input).value = "SN-001"
            app.screen.query_one("#nomenclature", Input).value = "M4 Carbine"
            app.screen.query_one("#category", Input).value = "weapon"
            await pilot.click("#add")
            await pilot.pause()
            table = app.screen.query_one("#items_table", DataTable)
            assert table.row_count == 1, f"expected 1 item, got {table.row_count}"

            # Back to dashboard
            await pilot.click("#back")
            await pilot.pause()

            # Add a borrower via Borrowers screen
            await pilot.click("#borrowers")
            await pilot.pause()
            await pilot.click("#add")
            await pilot.pause()
            app.screen.query_one("#full_name", Input).value = "SPC Smith"
            await pilot.click("#add")
            await pilot.pause()
            btable = app.screen.query_one("#borrowers_table", DataTable)
            assert btable.row_count == 1, f"expected 1 borrower, got {btable.row_count}"
            await pilot.click("#back")
            await pilot.pause()

            # Checkout flow
            await pilot.click("#checkout")
            await pilot.pause()
            items_table = app.screen.query_one("#items_table", DataTable)
            assert items_table.row_count == 1, f"expected 1 available item, got {items_table.row_count}"
            select = app.screen.query_one("#borrower", Select)
            select.value = 1  # borrower id 1
            app.screen.query_one("#condition_out", Input).value = "serviceable"
            await pilot.click("#checkout")
            await pilot.pause()

            # Check-in flow
            await pilot.click("#checkin")
            await pilot.pause()
            co_table = app.screen.query_one("#checkouts_table", DataTable)
            assert co_table.row_count == 1, f"expected 1 open checkout, got {co_table.row_count}"
            app.screen.query_one("#condition_in", Input).value = "serviceable"
            await pilot.click("#checkin")
            await pilot.pause()
            co_table = app.screen.query_one("#checkouts_table", DataTable)
            assert co_table.row_count == 0, f"expected 0 open checkouts after checkin, got {co_table.row_count}"
            await pilot.click("#back")
            await pilot.pause()

            # Maintenance flow: send item to maintenance then return it
            await pilot.click("#maintenance")
            await pilot.pause()
            mitems_table = app.screen.query_one("#items_table", DataTable)
            assert mitems_table.row_count == 1
            await pilot.click("#send")
            await pilot.pause()
            app.screen.query_one("#description", Input).value = "needs cleaning"
            await pilot.click("#send")
            await pilot.pause()
            service_table = app.screen.query_one("#service_table", DataTable)
            assert service_table.row_count == 1, f"expected 1 open service record, got {service_table.row_count}"

            await pilot.click("#return")
            await pilot.pause()
            app.screen.query_one("#resolution", Input).value = "cleaned and inspected"
            await pilot.click("#close")
            await pilot.pause()
            service_table = app.screen.query_one("#service_table", DataTable)
            assert service_table.row_count == 0, f"expected 0 open service records, got {service_table.row_count}"
            await pilot.click("#back")
            await pilot.pause()

            # History screen
            await pilot.click("#items")
            await pilot.pause()
            await pilot.click("#history")
            await pilot.pause()
            ch_table = app.screen.query_one("#checkout_history", DataTable)
            sv_table = app.screen.query_one("#service_history", DataTable)
            assert ch_table.row_count == 1, f"expected 1 checkout history row, got {ch_table.row_count}"
            assert sv_table.row_count == 1, f"expected 1 service history row, got {sv_table.row_count}"

            # Logout
            await pilot.click("#back")
            await pilot.pause()
            await pilot.click("#back")
            await pilot.pause()
            await pilot.click("#logout")
            await pilot.pause()
            assert app.current_user is None

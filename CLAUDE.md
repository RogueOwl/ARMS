# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

ARMS (Arms Room Management System) is a terminal UI, built with Python + Textual, for tracking arms room equipment: weapons by serial number, sign-out/sign-in history, optics assigned to weapons, and maintenance/service records. It targets headless Linux boxes (no desktop environment) and stores all data in a single local SQLite file.

## Commands

```bash
# Setup (first time)
python3 -m venv .venv
.venv/bin/pip install -e .

# Run
.venv/bin/arms                       # installed entry point
.venv/bin/python -m arms             # equivalent, no install needed beyond deps
.venv/bin/python -m arms --db-path /tmp/test.db   # point at a scratch DB

# Tests (runs in CI on every push via .github/workflows/smoke-test.yml)
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest tests/ -v

# There is no linter configured as of this writing.
```

There's a single end-to-end smoke test (`tests/test_smoke.py`), not a unit-test layer. It drives the real `ArmsApp` through Textual's `Pilot` test harness (`app.run_test()`), scripting clicks/input through the actual screens rather than testing pieces in isolation — see "Known layout gotcha" below before assuming a passing test means a screen is actually usable on a real terminal.

## Architecture

**Data flow**: `arms/db.py` is the only module that touches SQLite. It exposes plain functions (not a class/ORM) that take a `sqlite3.Connection` as their first argument — e.g. `db.create_weapon(conn, ...)`, `db.list_open_signouts(conn)`. Screens call these functions directly via `self.app.conn`; there is no repository/service layer in between.

**Connection and session state live on the App, not screens**: `ArmsApp` (in `arms/app.py`) owns `self.conn` (the sqlite3 connection, opened once at startup) and `self.current_user` (dict of the logged-in armorer, or `None`). Every screen reaches these via `self.app.conn` / `self.app.current_user`. `ArmsApp.login()` / `ArmsApp.logout()` are the only places `current_user` changes, and they use `switch_screen` to swap to Dashboard/Login respectively.

**Screen navigation**: One module per screen under `arms/screens/`, each a `textual.screen.Screen` subclass. Dashboard (`dashboard.py`) is the hub — it does deferred (function-local) imports of every other screen to avoid import cycles, then `push_screen()`s the right one based on which menu button fired. Sub-screens pop themselves via `self.app.pop_screen()` on a "Back" button and an `escape` binding. On first run (no armorer accounts exist yet), `ArmsApp.on_mount` routes to `BootstrapScreen` instead of `LoginScreen` to create the first account.

**Modals as forms**: Add/edit forms are `ModalScreen[bool]` subclasses living in the *same file* as the screen that uses them (e.g. `AddWeaponModal`/`EditWeaponModal` in `weapons.py`, `AddPersonnelModal`/`EditPersonnelModal` in `personnel.py`, `AddOpticModal`/`AssignOpticModal` in `optics.py`). They're pushed with a result callback (`self.app.push_screen(SomeModal(...), self._on_modal_result)`) and `dismiss(True/False)` to signal whether the caller should reload its table. `SignOutScreen` imports `AddPersonnelModal` from `personnel.py` directly (the one cross-screen import) so a person can be added inline during sign-out without leaving the screen — this is the intended fast path for signing out many weapons before the roster's fully populated; edits (rank/section) happen later from the Personnel screen via `EditPersonnelModal`.

**Batch-add is a serial-splitting convention, not a schema feature**: `AddWeaponModal` and `AddOpticModal` both take a single comma-separated "serial number(s)" `Input`, split/strip/dedupe it client-side, validate none of the resulting serials already exist, then loop calling `db.create_weapon`/`db.create_optic` once per serial with the same nomenclature/type/notes. There's no batch-insert in `db.py` — if you add another batch-addable entity, follow this same split-validate-loop shape in the modal rather than pushing batching into the data layer. `AddWeaponModal` additionally auto-sequences the stock number per serial via `_increment_stock_number()` (module-level in `weapons.py`, not `db.py` — same "batching is a modal concern" reasoning): the typed stock number is used as-is for the first serial, then each subsequent serial gets its trailing digit run incremented by one with the same zero-padding (`R005` → `R005, R006, R007, ...`). It raises `ValueError` if the stock number has no trailing digits and the batch has more than one serial (nothing sensible to increment) — the modal catches that and shows it as a normal validation error, it never reaches `db.py`.

**Back-dateable timestamps follow one pattern**: `db.now_str()` returns `datetime.now().strftime("%Y-%m-%d %H:%M:%S")` (local time, not SQLite's `datetime('now')` which is UTC — deliberately switched to local so manually-entered and auto-filled values in the same field are never off by a timezone offset from each other). Every screen that records an event time (`SignOutScreen`'s `signed_out_at`, `SignInScreen`'s `signed_in_at`, `OpenServiceModal`'s `opened_at`, `CloseServiceModal`'s `closed_at`) pre-fills an `Input` with `db.now_str()` in `on_mount`, and the corresponding `db.py` function (`open_signout`, `close_signout`, `open_service_record`, `close_service_record`) takes that timestamp as an explicit string argument rather than relying on a SQL column default — so back-dating is just "the armorer edited the pre-filled text box." If you add another event-time field, follow this pattern (explicit param + `db.now_str()` pre-fill) rather than a SQL `DEFAULT`, or it won't be back-datable. Only `created_at` columns (not user-facing/back-datable) still use the SQL `datetime('now')` default.

**Domain model** (see `SCHEMA` in `arms/db.py` for the authoritative version):
- `weapons` have a `status` column (`in_arms_room` / `signed_out` / `in_maintenance`) that is the single source of truth for current state — it's updated transactionally alongside `signouts`/`service_records` rows inside `db.py` functions like `open_signout`, `close_signout`, `open_service_record`, `close_service_record`. Screens never set weapon status directly. There is deliberately no `category` column (removed on request — optics are tracked separately in their own table, so everything in `weapons` is assumed to be a weapon); migrated databases still have a dangling, unused `category` column (see migration note below), fresh ones don't. `stock_number` is required (`NOT NULL`, no `DEFAULT` on fresh installs — every caller of `db.create_weapon` must supply one) but is *not* unique at the DB level, unlike `serial_number`; nothing stops two weapons from sharing a stock number, by design, since migrated rows backfill it to `''`. The Weapons screen doesn't display the internal `id` at all anymore — `stock_number` and `serial_number` are the user-facing identifiers; `id` is still the real primary key and FK target everywhere, just not shown.
- `db.delete_weapon()` is a real `DELETE`, not a soft-delete/status flag — but `db.weapon_has_history()` (any row in `signouts` or `service_records` referencing it) must be checked by the caller first and used to block the delete in the UI; `WeaponsScreen` does this before ever offering the confirm dialog. There's no DB-level trigger or constraint enforcing this — if you add a new way to delete a weapon, you must re-check `weapon_has_history()` yourself. Deleting does auto-unassign (not delete) any optics pointing at it via `assigned_item_id`.
- `personnel` (the roster of people who sign equipment out) are intentionally separate from `users` (armorer accounts that log into ARMS itself). Don't conflate them. `personnel` has no unique-ID field by design (removed on request) — just `full_name`/`rank`/`section`/`active`.
- `optics` are a separate serialized entity from `weapons`, linked via a nullable `optics.assigned_item_id -> weapons.id`. No uniqueness constraint on that column — a weapon can have more than one optic assigned (e.g. a sight plus a magnifier) — so always query with `db.get_optics_for_item()` expecting a list, never assume at most one.
- `signouts` and `service_records` are append-style history tables (open = `signed_in_at IS NULL` / `status = 'open'`); `db.item_history()` joins both for the per-weapon History screen. The FK columns stayed `item_id`/`assigned_item_id` even after the `items`→`weapons` table rename below — only the table name changed, not these column names, matching precedent from the earlier `checkouts`→`signouts` rename (`item_id` there didn't become anything else either). Don't "fix" this inconsistency without a reason; it's intentional precedent, not an oversight.

**Styling**: all screens share one stylesheet, `arms/app.tcss` (`ArmsApp.CSS_PATH`). Classes used across screens: `.panel` (top-level screen body — must be a `VerticalScroll`, not `Vertical`, so content isn't unreachable on small terminals), `.form-box` (modal/form containers), `.menu-grid` (Dashboard's button grid), `.actions` (button rows), `.error` (inline validation labels).

## Known layout gotcha

Textual's `Pilot.click(selector)` clicks at a widget's literal screen coordinates and does **not** auto-scroll — so a widget that's scrolled out of view in a `VerticalScroll` raises `OutOfBounds` even though a real user tabbing to it would have it auto-scroll into view. When testing interactively with Pilot, either size the virtual terminal generously (e.g. `app.run_test(size=(100, 50))`) or focus the widget first instead of clicking it. This already caused one real bug during development (Dashboard buttons stacked in a plain `Vertical` overflowed an 80x24 terminal and were unclickable) — it's why the Dashboard menu is a grid and every other screen's `.panel` is a `VerticalScroll`. Keep new screens consistent with that pattern.

Separately: two `pilot.click(selector)` calls on the *exact same screen position* in quick succession (e.g. clicking the same "Delete" button twice for two different table selections, since the button itself doesn't move) can get coalesced by Textual's click-timing logic into a double-click, and the second `Button.Pressed` never fires — the screen just silently doesn't respond. This is a Pilot/test-timing artifact, not a real input bug (confirmed via `Button.press()`, which bypasses coordinate-based click simulation entirely and works fine every time, and via manual use). If a test needs to click the same button position twice for two different row selections, put a real `await asyncio.sleep(0.6)` (not `pilot.pause()`, which doesn't advance wall-clock time) between the two clicks to break the coalescing window — see the delete-twice sequence in `tests/test_smoke.py` for the pattern.

## Auth

Password hashing (`arms/auth.py`) is PBKDF2-HMAC-SHA256 via stdlib `hashlib`/`secrets`/`hmac` only — no third-party crypto dependency. `hash_password` returns `(salt, hash)`; `verify_password` uses `hmac.compare_digest`. Follow this pattern (stdlib-only) if you touch auth.

## Branding

`arms/branding.py` has one function, `get_banner()`, used by both `LoginScreen` and `BootstrapScreen`. It returns the contents of `~/.config/arms/banner.txt` (path overridable via `ARMS_BANNER_PATH`) verbatim if that file exists and is non-empty, else falls back to `DEFAULT_BANNER` (hand-built ASCII art reading "ARMS" + a subtitle line). This is the "optional unit-specific branding" mechanism — a unit swaps in their own banner by dropping a text file at that path, no code change or recompile needed.

The banner `Static` widgets are constructed with `markup=False` — ASCII art routinely contains `[`/`]` characters that Rich's markup parser would otherwise try to interpret as style tags and silently eat. If you add another place that renders a user- or file-supplied string (as opposed to a string you wrote yourself in source), default to `markup=False` there too unless you specifically want markup support.

Banner alignment relies on `.banner`'s `content-align: center middle;` in `app.tcss`, which centers the *rendered block* as a whole. Deliberately not using `text-align: center`, which would center each line independently — since banner lines are rarely all the same width (ours aren't — the "Arms Room Management System" subtitle is wider than the art above it), per-line centering would shift each row sideways by a different amount and visibly break the art's column alignment.

## Data location

Default DB path is `~/.local/share/arms/arms.db` (`db.DEFAULT_DB_PATH`), overridable via `--db-path` or the `ARMS_DB_PATH` env var (wired up in `arms/app.py:main`). `db.connect()` runs `_migrate_legacy_schema()` *before* the `SCHEMA` script, then runs `SCHEMA`'s `CREATE TABLE IF NOT EXISTS` statements.

There is still no real migration framework — `_migrate_legacy_schema()` is a growing set of one-off, hand-written upgrades (table/column `ALTER`s, each gated on checking `sqlite_master`/`PRAGMA table_info` for the old name before the new one exists): `borrowers`→`personnel` (+ `unit`→`section`), `checkouts`→`signouts` (+ `checked_*`→`signed_*`, `borrower_id`→`personnel_id`), `items`→`weapons`, and a same-table `ALTER TABLE weapons ADD COLUMN stock_number ... DEFAULT ''` for databases that have a `weapons`/`items` table but no `stock_number` column yet (added-column migrations don't need the `old-name-not-yet-taken` guard that renames do — just "does the column already exist"). It runs *before* `SCHEMA` specifically so renamed tables exist under their new names before `CREATE TABLE IF NOT EXISTS` would otherwise create them empty. Columns that were simply dropped from the product (like `category`, like `personnel.id_number` before it) are left in place on migrated databases rather than `DROP COLUMN`ed — harmless dead columns, avoids relying on newer SQLite features, and matches existing precedent. If you rename/restructure tables or columns again, add another guarded block here rather than just editing `SCHEMA` — this app has real user data in the wild (not just test fixtures) and schema changes must preserve it. Test any migration against a *copy* of a real data file (not just a fresh test DB) before considering it done.

## Debian packaging

`scripts/build-deb.sh` builds `dist/arms-tui_<version>_<arch>.deb` by running a Debian container (via Docker/Podman — whichever is found first) that creates a private venv at `/usr/lib/arms-tui/venv` (`python3 -m venv --copies`, so the interpreter is a real copy, not a symlink that'd break on relocation), `pip install`s this project into it, and writes a thin `/usr/bin/arms` wrapper that execs that venv's `python -m arms`. Metadata comes from `packaging/control.in` (placeholders `__VERSION__`/`__ARCH__`, substituted via `sed`) and `packaging/copyright`; `VERSION` is read from `pyproject.toml` on the host before entering the container. The package declares `Depends: python3 (>= 3.9)` only — Textual is bundled, not an apt dependency — so it installs on stock Debian without needing `python3-textual` to exist in the archive.

This is why `[tool.setuptools.package-data] arms = ["app.tcss"]` exists in `pyproject.toml`: a non-editable `pip install` (which is what happens inside the venv the .deb ships) drops non-`.py` files unless they're declared as package data. An editable dev install (`pip install -e .`) masks this because it symlinks back to the source tree, so if ARMS ever gains another non-Python data file, it must be added to that `package-data` list or the packaged app will throw `StylesheetError`/similar at runtime despite dev and `pytest` working fine.

When changing packaging, validate inside a container rather than trusting `dpkg-deb --build` succeeding — a build can produce a structurally valid `.deb` that still fails to run for reasons like the one above. The pattern that caught it: install the `.deb` in a clean `debian:stable` container, then drive the *installed* venv's `arms.app.ArmsApp` through `app.run_test()` (same Pilot technique as `tests/test_smoke.py`) rather than just `import`-checking it.

## Arch packaging

`scripts/build-arch.sh` is the Arch counterpart: same vendored-venv approach (`/usr/lib/arms-tui/venv`, `/usr/bin/arms` wrapper exec'ing `venv/bin/python -m arms`). It branches on whether `makepkg` is already on `PATH`:
- If so (a real Arch machine), it builds directly on the host — Arch is rolling-release, so there's no fixed version to cross-build against; whatever `python` is currently installed is the right one to build with.
- If not (e.g. CI's `ubuntu-latest` runner), it falls back to an `archlinux:base-devel` container via Docker/Podman — same idea as `build-deb.sh`'s container, except `makepkg` refuses to run as root, so the container branch creates an unprivileged `builder` user and runs `makepkg` via `su builder -c ...`. `ARMS_ARCH_FORCE_CONTAINER=1` forces the container branch even on an Arch host, which is how this fallback path was validated (don't rely on CI alone to exercise it if you touch this script — run it locally with that env var set).

Either branch generates `packaging/PKGBUILD` from `packaging/PKGBUILD.in` (same `__VERSION__`-substitution pattern as `control.in`) and moves the result into `dist/`, deleting generated `PKGBUILD`/`src`/`pkg` (all gitignored — only `PKGBUILD.in` is tracked).

The PKGBUILD sets `options=('!debug' '!strip')`. Without it, `makepkg` splits off an `arms-tui-debug` package and runs `gdb-add-index` against the copied `python` binary, which is pointless for a vendored interpreter and was also the trigger for a cosmetic `bsdtar: ... Can't translate pathname ... to UTF-8` warning during archive creation — harmless (the real package still builds correctly either way, confirmed by checking the archive contents), but noisy enough to disable outright.

`makepkg`'s packaging-issue check flags `$srcdir` path leaks in the built venv (stale absolute paths baked into `pyvenv.cfg`'s `command =` line, and into a few unused console-script shebangs like `venv/bin/arms`, `pygmentize`, `activate*`) — this is a real artifact of building the venv in `packaging/src/venv` and then `cp -a`-ing it into `$pkgdir`, but it's harmless for us: `sys.prefix`/site-packages resolution is based on where `pyvenv.cfg` actually sits relative to the running `python` binary, not on any path string stored inside it, and the app is launched via `venv/bin/python -m arms` (never the stale `venv/bin/arms` script). Verified by extracting the built package to an arbitrary relocated path and driving it through `app.run_test()` there — don't skip that check if you touch this script, since it's the only thing that proves relocation actually works.

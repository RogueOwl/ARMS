# ARMS - Arms Room Management System

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A terminal UI for tracking arms room equipment: weapons by serial number,
sign-out/sign-in history, optics assigned to weapons, and
maintenance/service records. Runs on any Linux machine with Python 3.9+
and a terminal - no desktop environment or GUI libraries required.

## Requirements

- Python 3.9+
- A terminal at least 80x24 (larger is more comfortable; forms scroll if
  your terminal is small - use Tab/Shift+Tab or the mouse wheel to reach
  controls that don't fit)
- Every button has a keyboard shortcut: hold Alt and press the letter
  underlined in it. On the Dashboard, the letter alone is enough. (A text
  screen without a desktop shows the letter in another color instead.)

## Install

### From a .deb (recommended for a Debian arms room box)

```bash
sudo apt install ./arms-tui_<version>_<arch>.deb
```

Use the `amd64` file on an ordinary PC and the `arm64` file on a Raspberry
Pi. The Pi needs the 64-bit Raspberry Pi OS based on Debian 13 (trixie):
`dpkg --print-architecture` should say `arm64`, and `/etc/os-release` should
say `trixie`. The package installs on Debian 12 (bookworm) but won't start
there.

The package bundles its own private virtualenv under `/usr/lib/arms-tui`
(including Textual), so it has no `python3-textual`-style dependency on
Debian's repos - just `python3 (>= 3.9)`, which is already on the system.
It installs a single `arms` command on your `PATH` and removes cleanly via
`sudo apt remove arms-tui`.

To build the `.deb` yourself (requires Docker or Podman, used to build and
package inside a real Debian container so the bundled interpreter is
ABI-matched to a Debian system):

```bash
./scripts/build-deb.sh
```

The built package lands in `dist/`. It's built for the machine's own
architecture, so running this on a Pi gives an `arm64` package. To build that
on a PC instead, set `ARMS_DEB_ARCH=arm64`, which needs QEMU emulation
(`qemu-user-static` and its binfmt support) installed. For Debian 12, set
`ARMS_DEB_BUILD_IMAGE=debian:bookworm`.

### Dedicated ARMS system

Every package includes `arms-dedicated`, which turns the computer it's
installed on into a dedicated ARMS machine:

```bash
sudo arms-dedicated enable    # then restart
```

The screen then opens ARMS at startup instead of a login prompt or desktop.
Quitting ARMS (Ctrl+Q) opens a menu to shut down, restart, or set the clock,
but not a command line. It needs systemd and `sudo`.

- **Better looks:** `sudo arms-dedicated enable --i3` also installs the
  [i3](https://i3wm.org) window manager (from the internet) and shows ARMS in
  it, with smoother text, full color, and the date and time along the bottom.
  It's locked down to ARMS, like the text screen. If the computer's graphics
  don't work with it, ARMS appears on the text screen as before. You can add it
  to an existing dedicated system the same way, and `enable --no-i3` goes back.
- **Computers with a desktop:** the desktop stays off, so `enable` warns about
  it and asks a second time. If the computer is also used for other work, just
  run `arms` in a terminal window instead.
- **Existing records** in `/opt/arms` are used as they are. If there are none
  yet, it offers to copy in an older database that's still in your home folder. For one somewhere else, add `--import /path/to/arms.db`.
- **System menu:** ARMS's Dashboard gets a **System** button, described below.
- **Getting to Linux:** other accounts can still log in with Ctrl+Alt+F2 (and
  Ctrl+Alt+F1 goes back to ARMS), or over SSH. Make sure you know the password
  of one that can use `sudo` first.
- **Printers:** if CUPS isn't installed yet, **System > Recommended Packages**
  can do that. If you install it from Linux instead, do so before running this,
  or run this again afterwards, so that ARMS is allowed to add printers.
- **Undoing it:** `sudo arms-dedicated disable`, or uninstalling ARMS, brings
  the normal login back. The records stay in `/opt/arms`, and i3 stays installed.

The Raspberry Pi image below is already set up this way.

**System**, on the Dashboard of a dedicated system, shows the computer's
address, clock, disk space and versions, and has:

- **Network** (administrators only): connect to Wi-Fi, or switch a connection
  between an automatic (DHCP) and a fixed address. It also shows the MAC
  addresses, which a network's administrators may ask for. This needs
  NetworkManager, which Raspberry Pi OS and Fedora use by default; on Debian and
  Arch you may have to install it. Networks that need a user name or certificate
  (802.1X) have to be set up from a Linux login. **Turn On SSH** lets people
  log in from another computer, with the name and password of a Linux account
  (not an ARMS account).
- **Date and Time**, including the timezone. With a network connection, the
  computer normally corrects its clock by itself.
- **Back Up to USB**: copies the database to a FAT32 or exFAT drive, and says
  when it's safe to unplug. It's on the Backups screen too.
  **To USB...** in the print dialogs (MAL, DA 2062s, DA 3749s, SF 701/702 and Inventories) saves the PDF to a drive
  the same way.
  Both can also save to an **Android phone** or tablet connected by USB: unlock
  it, tap its USB notification, choose *File transfer*, then choose **Look
  Again** in ARMS. Files go in the phone's Download folder.
  **Import...** on the Documents screen imports PDFs to print, the same way.
- **Updates** (administrators only) installs one of:
  - *Linux updates*, from the internet. Not on Arch, where a new Python version
    can stop ARMS until its package is rebuilt; update that from a Linux login.
  - *A new ARMS version*, from a USB drive or an Android phone. First copy the
    new package (`.deb`, `.rpm` or `.pkg.tar.zst`) to the top folder of a FAT32
    or exFAT drive, or download it on the phone, so that it's in the Download
    folder. ARMS backs up its database, checks that the package is newer and
    runs on this computer, and restarts the computer afterwards.

  Only use packages from a source you trust: they get full control of the
  computer, and ARMS can't tell who made them.
- **Recommended Packages** (administrators only) installs what parts of ARMS
  need, from the internet: CUPS for printing, `pdftotext` for reading
  publications, and figlet with more fonts for the login banner. It shows what's
  missing. On Arch, the extra fonts are only in the AUR and have to be installed
  from a Linux login.
- **Restart** and **Shut Down**.

### Raspberry Pi image

To turn a Raspberry Pi into a dedicated ARMS machine, build an SD card image
that boots straight into ARMS:

```bash
ARMS_PI_PASSWORD='choose-one' ./scripts/build-pi-image.sh
```

It needs Docker, and uses the arm64 `.deb` in `dist/`. The result is
`dist/arms-pi_<version>.img.xz`, which you can write to a card with Raspberry
Pi Imager ("Use custom"; skip its customization settings). It's Raspberry Pi
OS Lite with ARMS and CUPS added, for any Pi with a 64-bit processor (Pi 3, 4,
5, Zero 2 W and their variants).

- **Leaving ARMS:** Ctrl+Q opens a menu to shut down, restart, or set the
  date. Shut down from there before unplugging the Pi.
- **Check the date.** Most Pis have no battery-backed clock (the Pi 5 takes an
  optional battery). Without a network, the date picks up from where it was
  when the Pi was last on, so sign-outs would get the wrong date until you set
  it from the menu.
- **Wi-Fi** is off until you choose **System > Network > Wi-Fi** in ARMS and
  enter your country.
- **Maintenance login:** `ARMS_PI_PASSWORD` sets the password of the `pi`
  account, which can use `sudo`. Press Ctrl+Alt+F2 to log in and Ctrl+Alt+F1 to
  go back to ARMS. Without it, nobody can log in to Linux, unless you put a
  [`userconf.txt`](https://www.raspberrypi.com/documentation/computers/configuration.html)
  on the card's boot partition. Anyone with the image can try to crack the
  password, so don't share an image built with one. SSH is off, until you
  turn it on under **System > Network**.
- **Other settings:** `ARMS_PI_TIMEZONE` (default: the building computer's) and
  `ARMS_PI_KEYBOARD` (default: `us`).
- **Data and updates:** the database is in `/opt/arms`.
  Writing a new image to the card erases it. To update ARMS, use **System >
  Updates** with the new arm64 `.deb` on a USB drive or phone instead.

To try the image without a Pi, run `./scripts/test-pi-image.sh`. It boots a
copy in QEMU and prints how to log in; it needs `qemu-system-aarch64` and
`mtools`.

### From an Arch package

```bash
./scripts/build-arch.sh        # requires the base-devel group (makepkg, fakeroot)
sudo pacman -U dist/arms-tui-<version>-<rel>-<arch>.pkg.tar.zst
```

Same approach as the `.deb`: a private venv under `/usr/lib/arms-tui`
bundling Textual, with a thin `/usr/bin/arms` launcher, so the only
runtime dependency is `python`. Unlike the `.deb`, this builds directly
on the local machine with `makepkg` rather than in a container - Arch is
rolling-release, so there's no fixed version to cross-build against;
building against whatever `python` is currently installed is the normal
thing to do. Remove with `sudo pacman -R arms-tui`.

There are packages for `x86_64` (ordinary PCs) and `aarch64` (64-bit ARM, such
as a Raspberry Pi running [Arch Linux ARM](https://archlinuxarm.org/)). The
script builds for the machine's own architecture. Set `ARMS_ARCH_ARCH=aarch64`
or `x86_64` to build for the other one, which needs Docker or Podman and QEMU
emulation, as for the `.deb`.

### From a Fedora RPM

```bash
sudo dnf install ./arms-tui-<version>-<rel>.<arch>.rpm
```

Use the `x86_64` file on an ordinary PC and the `aarch64` file on a 64-bit ARM
computer; `uname -m` says which one it is. The package only works on the Fedora
release it was built for, which is in its name (`fc45` is Fedora 45). Remove
with `sudo dnf remove arms-tui`.

To build it yourself (requires Docker or Podman), run `./scripts/build-rpm.sh`.
It builds for the machine's own architecture and the latest Fedora release. Set
`ARMS_RPM_ARCH=aarch64` or `x86_64` to build for the other architecture, which
needs QEMU emulation, and `ARMS_RPM_BUILD_IMAGE=fedora:NN` for another release.

### From source

```bash
sudo apt install python3-venv   # if not already present
python3 -m venv .venv
.venv/bin/pip install .
```

This installs ARMS and its one dependency, [Textual](https://textual.textualize.io/),
into a local virtual environment.

## Run

```bash
arms                 # if installed via the .deb
.venv/bin/arms        # if installed from source into a venv
```

The first time you run ARMS, you'll be prompted to create the first
armorer account. After that, armorers log in with a username/password.

## Branding

The login and account-creation screens show an ASCII art banner, which
defaults to an ARMS logo. For unit-specific branding, either:

- Use the **Branding** screen from the Dashboard - type or paste your
  unit's text/ASCII art, Save, and it's live on the login screen
  immediately (next logout/login, or next launch). Reset clears it back
  to the default ARMS logo.
  - **Big Text...** makes the banner from text you type, in big letters.
    Enter starts a new line. Page Up and Page Down go through the fonts, with a
    preview that follows along. **Use
    This** puts the result in the editor, where you can still change it before
    you Save. Your
    text's size is shown with the largest recommended for your terminal: wider
    banners get broken up, and higher ones push the Log In button off the
    screen. It needs the `figlet` command, from the package of that name.
    For more fonts, install `toilet-fonts` on Debian, `python3-pyfiglet` on
    Fedora, or `figlet-fonts` and `figlet-fonts-extra` from the AUR on Arch.
- Or drop your own banner text (any plain text, including your own
  ASCII art) directly at `/opt/arms/banner.txt`, or point
  `ARMS_BANNER_PATH` at a different file. If the file doesn't exist, the
  default banner is shown instead.

Both do the same thing - the Branding screen just saves to that same
file for you.

## Data

ARMS keeps everything in `/opt/arms`, shared by every account on the computer:
the database (`arms.db`), its automatic backups, imported documents and
publications, and the custom banner.

Only members of the `arms` group can open that folder, since the database
includes the roster and password hashes. To let an account use ARMS:

```bash
sudo usermod -aG arms NAME    # then log out of Linux and back in
```

The packages create the folder and the group. When running from source, do it
once with `sudo packaging/arms-dedicated data-folder`.

**Upgrading from 0.15.3 or earlier:** each account used to have its own
database in `~/.local/share/arms`, and banner in `~/.config/arms`. The first
account to start the new version has its database, backups and banner moved to
`/opt/arms`, and the old database is kept as `arms.db.moved`. If more than one
account had a database, start ARMS first from the one you want to keep. ARMS
doesn't merge the others, but tells their owners about it.

It's backed up automatically once a day, when ARMS starts or someone logs in,
to a `backups` folder next to the database. The last 14 automatic backups are
kept. Those are on the same disk, so also use **Backups** on the Dashboard to
copy the database to a USB drive or another mounted folder now and then.
Manual backups are never deleted automatically. Backups hold everything in
ARMS, including the roster and password hashes, so store them accordingly.

To restore one, quit ARMS everywhere, move `arms.db` aside (along with
`arms.db-journal`, if there is one), and copy the backup into its place:

```bash
cd /opt/arms
mv arms.db arms.db.old
cp backups/arms-auto-2026-12-15.db arms.db
chmod 660 arms.db    # so that every account in the arms group can use it
```

To use a different database path, pass `--db-path /path/to/arms.db` or set `ARMS_DB_PATH`.

## Running over SSH

ARMS works like any other terminal program over SSH - just SSH into the
Debian box and run `arms`. Armorers with their own Linux accounts
all see the same records, once they're in the `arms` group (see "Data").

## Concepts

- **Weapons** - tracked by stock number and serial number, with a
  nomenclature, status (in arms room / signed out / in maintenance), and
  notes. Editable (including the serial) and deletable from the Weapons
  screen - deleting is blocked if the weapon has any sign-out or
  maintenance history, to protect the audit trail. The Weapons screen
  lets you add several at once: enter comma-separated serials and the
  nomenclature/notes you type apply to every one of them. The stock
  number you type is used for the first serial and auto-incremented for
  the rest (e.g. stock number `R005` with 4 serials assigns `R005`,
  `R006`, `R007`, `R008` in the order the serials were typed).
- **Optics** - separately serialized gear (ACOGs, Aimpoints, etc.) that can
  be assigned to a weapon, also addable in batch the same way. A weapon's
  currently assigned optic(s) show up on the Weapons screen and in its
  History. Each sign-out also records the optic that went out with the
  weapon, so Sign In can remind you to check for it, and History still shows
  it if the optic is later moved to another weapon or deleted. **View
  History** on the Optics screen lists every sign-out an optic went on: the
  weapon, who had it, and when. Correcting an optic's serial keeps its
  history.
- **Personnel** - the roster of people who can sign equipment out (name,
  rank, section). Independent from armorer login accounts. If someone's
  not in the roster yet (e.g. signing out a few dozen weapons before it's
  been fully set up), just type their rank and name together into the
  "New Personnel..." field right on the Sign Out screen, like `CPT Smith`
  or `1LT Johnson` - ARMS splits the leading rank off automatically (it
  recognizes a short all-caps/digit token like `CPT`, `1LT`, `WO1`) and
  signs the weapon out to them as soon as you click Sign Out (or just
  press Enter in that field). Fill in their section later from the
  Personnel screen. That field locks itself (and clears) once you pick
  someone from the dropdown above it instead, so the two don't conflict.
  People you've made inactive are in a separate table, which **Show
  Inactive** swaps to; reactivate them there. Making someone inactive also
  unassigns their weapons on the MAL, and reactivating doesn't undo that.
  Someone who still has a weapons card can't be made inactive until it's
  turned in.
  **Issue Card...** records that someone was given a weapons card (DA Form
  3749). The weapon assigned to them on the MAL is filled in, but you can pick
  another; if that one is assigned to someone else, ARMS warns you first.
  Several people can have a card for the same weapon. The date can be
  back-dated. **Turn In Card...** lists the cards someone has, to turn in one
  or several. Printing cards on the DA 3749s screen doesn't mark them as issued.
  **Card Log...** prints blank log pages for the paper trail, filled in by
  hand: stock number, serial, optic serial, name, signature, date signed, and
  the armorer's initials at turn-in.
- **Armorers** - the people operating ARMS itself. Every sign-out, sign-in,
  and service record is attributed to the logged-in armorer. So that nobody
  works under someone else's name, ARMS logs out after 15 minutes without use,
  with a warning 30 seconds before. Anything typed but not saved is lost then.
  Administrators can change the time, or turn this off, on the Armorers screen.
- **Monthly IDS test** - from the start of each month, a reminder to test the
  IDS (alarm system) pops up after logging in. **Snooze** (or Escape) hides it
  from you until the next day, and **Dismiss** ends it for all armorers until
  the next month.
- **Sign Out / Sign In** - signing a weapon out to a person and back in,
  with the condition and notes kept separately for each end. Signing in can optionally route the
  weapon straight into maintenance - check the box and describe the
  issue, and a real service record is opened for it, same as sending it
  to maintenance from the Maintenance screen, so it shows up there
  correctly. The sign-out/sign-in date is pre-filled with today but
  editable, for back-dating entries. If you enter an expected return date,
  the Sign In screen shows it and marks the weapon `OVERDUE` once that day
  has passed, and the Dashboard shows how many are overdue. Sign Out warns if
  the person has no weapons card on record for the weapon, but doesn't stop
  you. It doesn't if no cards are recorded in ARMS at all.
- **Maintenance** - open/close service records against a weapon, with a
  description, who performed the work, and resolution notes. The
  opened/closed dates are likewise pre-filled but editable. Both lists -
  weapons in the arms room (for sending to maintenance) and open service
  records (for returning to service) - can be acted on in batches: press
  Space (or click) to select each one, or hold Shift with Up/Down or
  PageUp/PageDown to select a range. Selected rows are marked with a `*` and
  stay selected while you filter or sort, and the button shows how many
  there are. The same description/performed-by or resolution applies to all
  of them. With nothing selected, the highlighted row is used. Sign In
  works the same way.
- **MAL** - the Master Authorization List: who each weapon is assigned to, and
  when they were issued its weapons card (on the Personnel screen). Anyone
  else who has a card for the weapon is listed by name. Type `not issued` in
  the filter to find the assigned weapons whose card that person hasn't been
  issued. The printed list leaves the cards out.
  **Print / PDF...** on that screen prints the whole list, or saves it as a
  PDF to print later. Weapons are grouped by name and listed by stock
  number, with serial, optic type and serial, and assigned person. Direct
  printing uses CUPS (the `lp` command, from `cups-client` on
  Debian/Fedora or `cups` on Arch) and offers whichever printers are set
  up there; saving a PDF needs nothing extra. Its **Double-sided** switch
  prints on both sides of the paper, on a printer that can; the choice is
  remembered.
- **DA 2062s** - prints hand receipts (DA Form 2062) in batches, one per
  weapon. The list shows who each weapon is assigned to on the MAL, and can
  be filtered by name or section. Tick the weapons, set what goes in the FROM box, and add any
  additional items, such as a sling, bipod, or magazines, each with its own
  quantity and UI. Each form lists the weapon, its serial and stock number, then its optic
  and serial if one is assigned, then the ticked additional items. FROM,
  the items and the TO switch are remembered. TO is filled in with the person the weapon is
  assigned to on the MAL, or left blank to write in if there is none or the
  "Fill in TO" switch is off. ARC,
  CIIC and columns A-F are always left blank. **Material Numbers...** optionally sets the NSN for each
  type of weapon and optic. ARMS draws the DEC 2023 edition of the form
  itself, because the Army's PDF only opens in Adobe Reader.
- **DA 3749s** - prints weapons cards (DA Form 3749, Equipment Receipt), one
  per ticked weapon. Box 1 is set once for the arms room and remembered, box 2
  is the stock number, box 3 the material number set with **Material
  Numbers...**, then the serial and nomenclature. Box 6 says Arms Room, and box 7
  is the name of the person the weapon is assigned to on the MAL, or blank to
  write in. Signature and grade are always left blank. Single-sided, four cards
  fit on a sheet, each front beside its reverse to fold, as on the official
  form. With **Double-sided** on, a sheet holds eight: the fronts on one side and
  the reverses behind them on the other. It needs a printer that prints on both
  sides; a saved PDF must be printed double-sided, flipping on the long edge.
- **SF 701/702** - prints a month's SF 701 (Activity Security Checklist) and
  SF 702s (Security Container Check Sheet). The month is this one, or the next
  one during a month's last week, and can be changed. Room number starts as
  "Arms Room". Division/Branch/Office (SF 701), building and container numbers
  (SF 702), and the SF 701's eight items are set once and remembered. One SF
  702 is printed for each container number, separated by commas; its DATE
  column is always left blank to write in. ARMS draws both forms itself.
- **Inventories** - prints the opening and closing inventory as a pair of DA
  2062s listing the same items, with "Opening" or "Closing" in the TO box and
  "Arms Room" in the FROM box. The items are entered on this screen (stock
  number, item description and QTY AUTH) and remembered. They print in the order shown, which
  **Move Up** and **Move Down** change. They're separate from the
  weapons and optics in ARMS, which don't have to match. Those are shown in the
  top right corner, with the material number and count of each type: press Enter
  on one to copy it into a new item. UI and columns A-F
  are left blank to write in. The two forms are always on separate sheets. With more than
  19 rows, a form continues on the back of its sheet, on a printer that prints on
  both sides. If you print a saved PDF of such a long list yourself, print it
  double-sided, flipping on the short edge.
- **Documents** - other PDFs to print, such as SOPs and blank forms.
  **Import...** copies a PDF from a file on this computer: type its name, or
  use **Browse...** to look through folders, such as a USB drive you've
  mounted. On a dedicated system, **From USB...** takes the place of
  Browse... and opens a FAT32 or exFAT drive, or an Android phone, itself;
  keep it plugged in until you import or cancel. In both, Enter opens a
  folder, Backspace goes back up, and Space ticks PDFs, in as many folders as
  you like. **Rename...** and **Delete** work on the highlighted document.
  Documents are kept in `/opt/arms/documents` for every account to print, with
  the same print dialog as the MAL (remembering **Double-sided**). For a
  PDF with several pages, **Print first page only** leaves out the rest; a
  saved PDF still has them all. **Copies** prints up to 99 at once. Many official Army forms (DA 2062, 2404, 3161
  and others) only open in Adobe Reader, and anything else prints just a page
  saying so. ARMS prints a blank copy of those that it draws itself, with as
  many rows as fit on the page where the form has buttons to add them (and
  without the column those buttons sit in), while
  **Save PDF** and **To USB...** keep the original, to fill in with Adobe
  Reader on another computer. A form ARMS can't draw, or one that was filled
  in and saved, is marked "Adobe only" and can only be saved. ARMS also fills
  in DA 2062s and DA 3749s itself, from their own screens. Documents aren't
  part of the backups, so keep the originals.
- **Publications** - regulations and other publications, to read and search on
  the screen as well as print. **Import...** works as on the Documents screen,
  but they're kept apart, in `/opt/arms/publications`. ARMS doesn't download
  them or check that they're current: get them from
  [armypubs.army.mil](https://armypubs.army.mil/) in a browser.
  - **Search their text** finds a word or phrase in all of them and lists the
    pages it's on. It also says if one couldn't be searched, such as a scan,
    which has no text.
  - **Read** (or Enter) opens one. Page Down reads on, Left and Right turn the
    page, `/` goes to the Find box, where Enter goes to the next match, and the
    Page box goes to a page. Pages are counted from the start of the PDF, so
    they can differ from the printed page numbers. Only the text is shown, and
    tables can come out jumbled: print those pages to see them properly.
  - **Print...** takes the pages to print, such as `12` or `3,7-9`, and suggests
    the one you're reading.

  Reading and searching need the `pdftotext` command, from `poppler-utils` on
  Debian and Fedora or `poppler` on Arch. Like documents, publications aren't
  part of the backups.
- **Checklist** - checks whether the arms room complies with the regulations.
  Each check says what to look for, where the requirement comes from and how to
  fix a shortcoming, and takes a GO, NO-GO or N/A and a note. **Regulation**
  opens the paragraph itself in Publications, if it's there. **Guides...** has
  more, such as what to do about something that can't be fixed right away, and
  **Start Over** clears all results for the next inspection. It doesn't replace
  an inspection by your physical security office, or local requirements.

  **Print...** prints everything marked NO-GO, or saves it as a PDF: what was
  noted, what's required, where that comes from and how to fix it, with the
  guides on dealing with shortcomings at the end, unless you turn them off. It
  also says how many checks are still to do. It lists the room's weaknesses,
  and a saved PDF isn't encrypted, so keep it locked up.

  Checks that have to be repeated every month or less often also have a
  **Done** date, today unless you change it, which GO saves. The list shows when
  each is due again, counted from that date. Once that day has passed, the check
  is OVERDUE and back under "To do", and the Dashboard shows how many there are.
  Daily and weekly checks have no due date. Start Over keeps the dates; **Clear**
  removes one check's.

  The checklist only opens while Publications has the original PDFs of AR
  190-11 (17 January 2019) and AR 190-13 (15 April 2026), under any name. Any
  other edition or a changed copy doesn't work. ARMS ships the checklist
  encrypted, and the results are encrypted too, also in backups; the key comes
  from those two documents. So anyone who can log into ARMS on a computer that
  has them can open it, and so can anyone else who has both documents and a
  copy of the files. Without them, the results can't be read, so keep both PDFs.
- **Printers** - add, remove and test printers, resume a paused one, and
  pick the default. **Add...** lists printers it finds on USB and the
  network, or takes an IP address. Most network printers need no driver; for
  others, type the model and pick a driver. These are the computer's own
  CUPS printers, so other programs see them too. This needs the full `cups`
  package with its service running, and a Linux account in the `lpadmin`
  group (Debian) or `wheel` (Fedora, Arch) to add, remove or resume. Any
  account can set its own default and print a test page.
- **History** - the full sign-out and service timeline for a single
  weapon, for accountability and audits.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m arms
```

The codebase is organized as:

- `arms/db.py` - SQLite schema and all data access
- `arms/storage.py` - the shared data folder, and moving older data into it
- `arms/auth.py` - password hashing for armorer accounts
- `arms/branding.py` - the login/bootstrap ASCII art banner
- `arms/backup.py` - automatic and manual database backups
- `arms/da2062.py` - the DA Form 2062 hand receipt, also used for inventories
- `arms/da3749.py` - the DA Form 3749 weapons card
- `arms/sf701.py`, `arms/sf702.py` - the SF 701 and SF 702 security checklists
- `arms/compliance_report.py` - the printed shortcomings from the checklist
- `arms/card_log.py` - the blank weapons card log
- `arms/mal_report.py` - the printed MAL's contents and page layout
- `arms/pdf.py` - minimal PDF writer
- `arms/printing.py` - printing and printer setup through CUPS
- `arms/mtp.py` - copying files to an Android phone
- `arms/console.py` - box characters that suit the terminal
- `arms/app.py` - the Textual `App` and screen navigation
- `arms/screens/` - one module per screen (login, dashboard, weapons,
  signout, signin, maintenance, optics, personnel, armorers, branding,
  printers, backups, hand receipts, inventories, history)

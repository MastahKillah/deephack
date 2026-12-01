"""The cooler's bootloader in the emulator (tools/emu/loader.py): the second half of a flash, what it does with
the FW_update.bin that the firmware left on the SD card (the first half is tests/test_flash.py). It is one
cooler's bootloader, read out of it through the patch: it is not in this repository, and neither is DeepCool's
firmware. Without both of them nothing here runs. Nothing here touches a real cooler.

What made these worth having: on another owner's cooler a flash ended dark, with the file on the card and the
old firmware untouched (issue #79). Here is what this bootloader does with such a card, and the two ways in
which it can end like that."""
import struct
import sys
import time
from pathlib import Path

import pytest

from deephack import firmware

pytest.importorskip("unicorn")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "emu"))
import bench  # noqa: E402
import boot  # noqa: E402
import fat  # noqa: E402
import loader  # noqa: E402
import uibin  # noqa: E402

pytestmark = pytest.mark.skipif(not (boot.DEFAULT_IMAGE.exists() and loader.DEFAULT.exists()),
                                reason="DeepCool's firmware image or the cooler's bootloader is not here")
AREA = range(boot.APP, loader.CHIP_FLASH, loader.SECTOR)         # the firmware's whole area, a sector at a time
FOLDER = {f"{loader.UPDATE}/readme.txt": b"a folder where the update file should be"}


@pytest.fixture(scope="module", autouse=True)
def quiet_emulator():
    import faulthandler

    was_on = faulthandler.is_enabled()
    faulthandler.disable()
    yield
    if was_on:
        faulthandler.enable()


@pytest.fixture(scope="module")
def stock() -> bytes:
    return boot.DEFAULT_IMAGE.read_bytes()


@pytest.fixture(scope="module")
def direct(stock) -> bytes:
    return firmware.direct_image(stock)


@pytest.fixture(scope="module")
def bootloader() -> bytes:
    return loader.DEFAULT.read_bytes()


def entry(image: bytes) -> int:
    return struct.unpack_from("<I", image, 4)[0] & ~1


def on_card(m: loader.Loader) -> dict[str, bytes]:
    return {name.lower(): content for name, content in m.files().items()}


def test_without_an_update_file_the_firmware_is_started_and_nothing_is_touched(bootloader, stock):
    m = loader.Loader(bootloader, stock, loader.card({}))
    assert m.start() == "firmware" and m.handed_over == entry(stock)
    assert not m.erased and not m.written and m.firmware(len(stock)) == stock
    assert "Jump to APP" in m.said[-1]


def test_an_update_file_is_installed_whole_and_kept_twice(bootloader, stock, direct):
    """The card as issue #79 had it: the update file and nothing else. This bootloader erases the firmware's
    whole area, writes the file, keeps two copies of it, deletes it and starts what it wrote."""
    m = loader.Loader(bootloader, stock, loader.card({loader.UPDATE: direct}))
    assert m.start() == "firmware" and m.handed_over == entry(direct)
    assert m.erased == list(AREA)                                        # all of it before a byte is written
    assert m.firmware(len(direct)) == direct
    rest = loader.CHIP_FLASH - boot.APP - len(direct)
    assert bytes(m.uc.mem_read(boot.APP + len(direct), rest)) == b"\xff" * rest
    assert bytes(m.uc.mem_read(0, boot.APP)) == bootloader               # and nothing below it
    assert on_card(m) == {"fw_app.bin": direct, "fw_backups.bin": direct}
    said = m.said
    steps = ["Check if FW_update.bin is existed.", "Backup file is non exist.", "upgrade start!",
             "Load boot.bin file successfully!", f"File size:{len(direct)} Byte", "Uninstall APP:57344 Byte",
             "Uninstall APP:520192 Byte", "Install APP:4096 Byte", f"Install APP:{len(direct)} Byte", "Install dome."]
    assert [said.index(step) for step in steps] == sorted(said.index(step) for step in steps)
    assert said[-1].endswith("Jump_To_App")


def test_the_file_as_the_firmware_itself_stores_it_is_found_and_installed(bootloader, stock):
    """Both halves of a flash: deephack sends an image to the running firmware, which stores it and restarts;
    the bootloader then finds that file, written by the firmware's own FatFs, and installs it. (The first
    96 KiB of DeepCool's image stand in, as in test_flash.py: a whole image takes a minute to send here.)"""
    image = stock[:96 * 1024]
    cooler = bench.EmulatedCooler()
    real_sleep, time.sleep = time.sleep, lambda seconds: cooler.run_for(seconds)
    try:
        firmware.send_update(cooler.driver(), image)
    finally:
        time.sleep = real_sleep
    cooler.run_for(1.0)
    m = loader.Loader(bootloader, stock, cooler.machine.sd.raw())
    assert m.start() == "firmware"
    assert m.firmware(len(image)) == image and m.erased == list(AREA)
    assert on_card(m) == {"fw_app.bin": image, "fw_backups.bin": image}


def test_the_installed_direct_drawing_firmware_starts_and_answers(bootloader, stock, direct):
    """From the reset to a firmware that answers: the bootloader installs the direct drawing image over
    DeepCool's, hands over, and what it wrote boots and says which patch it is."""
    m = loader.Loader(bootloader, stock, loader.card({loader.UPDATE: direct}), fat.build({"ui.bin": uibin.stock()}))
    assert m.start() == "firmware" and m.handed_over == entry(direct) and m.firmware(len(direct)) == direct
    m.go_on()
    cooler = bench.EmulatedCooler(machine=m)
    assert cooler.driver().draw_version() == firmware.PATCH_VERSION


def test_an_update_that_cannot_be_opened_without_a_backup_is_where_it_stays_for_good(bootloader, stock):
    """The one endless loop in the bootloader's own code: the update is found, cannot be opened (here: it is
    a folder), and there is no backup to install instead. Dark, off the bus, and nothing erased."""
    m = loader.Loader(bootloader, stock, loader.card(FOLDER))
    assert m.start() == "stuck" and m.forever == 0x2AC
    assert not m.erased and not m.written and m.firmware(len(stock)) == stock
    assert m.said[-2:] == ["Failed to open boot.bin file!", "Read backup file."]


def test_the_backup_is_installed_when_the_update_cannot_be_opened(bootloader, stock, direct):
    """Why nobody should put a FW_Backups.bin of their own on the card to try things out."""
    m = loader.Loader(bootloader, stock, loader.card({**FOLDER, loader.BACKUP: direct}))
    assert m.start() == "firmware" and m.handed_over == entry(direct)
    assert m.firmware(len(direct)) == direct and "Backup file is existed...." in m.said


def test_an_update_file_of_no_bytes_is_not_installed(bootloader, stock):
    m = loader.Loader(bootloader, stock, loader.card({loader.UPDATE: b""}))
    assert m.start() == "firmware" and m.handed_over == entry(stock)
    assert not m.erased and not m.written and m.firmware(len(stock)) == stock
    assert on_card(m) == {"fw_app.bin": b"", "fw_backups.bin": b""}      # the file is gone, two empty ones are there
    assert "File size" not in " ".join(m.said)


def test_an_erase_that_does_not_come_back_leaves_everything_as_it_was(bootloader, stock, direct):
    """The other way to end dark with the old firmware whole: the first thing an install does that a plain
    start does not is to call the chip's own erase routine. A chip on which that call does not return looks
    like issue #79's cooler: the file still on the card, no copies of it, nothing erased."""
    m = loader.Loader(bootloader, stock, loader.card({loader.UPDATE: direct}), erase_hangs=True)
    assert m.start() == "stuck" and m.forever == loader.ROM_ERASE
    assert not m.erased and not m.written and m.firmware(len(stock)) == stock
    assert on_card(m) == {"fw_update.bin": direct}
    assert m.said[-2:] == [f"File size:{len(direct)} Byte", "Uninstall APP:57344 Byte"]


def test_an_image_longer_than_the_firmwares_area_loses_its_end(bootloader, stock, direct):
    """No check of the size: the file is written a sector at a time until the chip's flash ends, and no further."""
    room = loader.CHIP_FLASH - boot.APP
    image = direct + bytes(range(256)) * ((room + 3 * loader.SECTOR - len(direct)) // 256)
    assert len(image) > room + 2 * loader.SECTOR
    m = loader.Loader(bootloader, stock, loader.card({loader.UPDATE: image}))
    assert m.start() == "firmware"
    assert m.firmware(room) == image[:room]
    assert m.written[-1][0] == loader.CHIP_FLASH - loader.SECTOR and sum(n for _, n in m.written) == room
    assert bytes(m.uc.mem_read(loader.CHIP_FLASH, loader.SECTOR)) == bytes(loader.SECTOR)       # nothing past the flash

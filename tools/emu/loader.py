"""The cooler's bootloader in the emulator: the 56 KiB below the firmware, which install a firmware update.

A flash is two programs: the running firmware stores the image as FW_update.bin on the SD card and restarts
the chip (tests/test_flash.py), and the bootloader then writes the file over the firmware. This runs the second
half: what the bootloader prints, what it erases and writes, what it leaves on the card, where it ends.
Nothing here touches a cooler.

    python tools/emu/loader.py                       a card with the direct drawing firmware as FW_update.bin, nothing
                                                     else, in a chip that runs DeepCool's
    python tools/emu/loader.py --update image.bin    another image as the update (stock: DeepCool's own)
    python tools/emu/loader.py --update none         no update file (empty: one of no bytes; folder: a folder of that name)
    python tools/emu/loader.py --also FW_Backups.bin the card holds that file as well (what is installed now)
    python tools/emu/loader.py --erase-hangs         a chip whose erase routine does not come back

The bootloader is DeepCool's and is in no file they give out. It was read out of one cooler through the direct
drawing patch (`python tools/fw/dump.py bootloader`) and is looked for at captures/bootloader.bin, which is not
in this repository; neither is DeepCool's firmware (see boot.py). What it does is told in
docs/firmware-analysis.md, "Versions 4 to 6".

Modelled beyond boot.py: the chip's ROM routines for its own flash, which boot.py lets return at once. The
bootloader calls them with interrupts off: 0x11000470 erases the 4 KiB sector whose number is in r0, 0x110004C0
writes r2 * 16 bytes from r1 to r0. That is read off the calls (the ROM is in no file either): an erase that is
followed by a write of 4 KiB pieces, and after them a firmware that starts, on the cooler as here.

This is one cooler's bootloader. Another cooler may carry another build, and its chip's ROM is its own
(issue #79: a cooler that went dark with the update file on its card).
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import boot  # noqa: E402
import fat  # noqa: E402
import uibin  # noqa: E402
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PRIMASK, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2  # noqa: E402

from deephack import firmware  # noqa: E402

DEFAULT = Path(__file__).resolve().parents[2] / "captures" / "bootloader.bin"
CHIP_FLASH = 0x80000                         # 512 KiB: the bootloader, then the firmware's area
VTOR = 0xE000ED08
ROM_ERASE, ROM_WRITE = 0x1100_0470, 0x1100_04C0
SECTOR = 0x1000
ENDLESS = b"\xfe\xe7"                        # "b ." : a branch to itself
UPDATE, KEPT, BACKUP = "FW_update.bin", "FW_APP.bin", "FW_Backups.bin"


def card(files: dict[str, bytes]) -> bytes:
    """An SD card with these files, as the emulated cooler's is formatted (boot.py)."""
    return fat.build(files, megabytes=64, cluster_sectors=8, label="COOLER")


class Loader(boot.Machine):
    """The chip from its reset: the bootloader at 0, `installed` as the firmware at 0xE000, `card` in the slot.

    `start` runs the bootloader, to where it hands over to the firmware or stays for good. Until then the timer
    ticks ten times as often, which only shortens the bootloader's waits. `go_on` lets the firmware run after
    that (bench.EmulatedCooler takes such a machine: the firmware boots and answers, with `flash` as its serial
    flash)."""

    def __init__(self, bootloader: bytes, installed: bytes, card: bytes, flash: bytes | None = None,
                 erase_hangs: bool = False):
        super().__init__(installed, flash=flash)
        self.uc.mem_write(0, b"\xff" * CHIP_FLASH)                # an erased flash reads FF
        self.uc.mem_write(0, bootloader)
        self.uc.mem_write(boot.APP, installed)
        self.sp, self.reset = struct.unpack_from("<II", bootloader, 0)
        self.sd.load(card)
        self.floor = 0
        self.erase_hangs = erase_hangs
        self.erased: list[int] = []                               # the sectors' addresses, in order
        self.written: list[tuple[int, int]] = []                  # (address, bytes)
        self.handed_over: int | None = None                       # where the firmware was entered
        self.forever: int | None = None                           # where it stays for good
        self.blocks_per_tick = boot.BLOCKS_PER_TICK // 10

    def _vector(self, number: int) -> int:
        base = struct.unpack("<I", self.uc.mem_read(VTOR, 4))[0]  # 0 at reset; the bootloader sets it for the firmware
        return struct.unpack("<I", self.uc.mem_read(base + 4 * number, 4))[0]

    def _on_rom(self, uc, address, size, data):
        if address == boot.IRQ_RETURN:
            return
        r0, r1, r2 = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        if address == ROM_ERASE and self.erase_hangs:
            self.forever = self.stuck = address
            uc.emu_stop()
            return
        if address == ROM_ERASE:
            self.erased.append(r0 * SECTOR)
            uc.mem_write(r0 * SECTOR, b"\xff" * SECTOR)
        elif address == ROM_WRITE:
            self.written.append((r0, r2 * 16))
            uc.mem_write(r0, bytes(uc.mem_read(r1, r2 * 16)))
        self.rom_calls[(address, (uc.reg_read(UC_ARM_REG_LR) & ~1) - 4)] += 1

    def _on_block(self, uc, address, size, data):
        if self.handed_over is None and self._interrupted is None:
            if boot.APP <= address < CHIP_FLASH:
                self.handed_over = self.stuck = address
                uc.emu_stop()
                return
            if size == 2 and bytes(uc.mem_read(address, 2)) == ENDLESS:
                self.forever = self.stuck = address
                uc.emu_stop()
                return
        if self._until_tick <= 1 and uc.reg_read(UC_ARM_REG_PRIMASK):
            self._until_tick = 2            # interrupts are off: the tick waits, as on the chip. (The bootloader
        super()._on_block(uc, address, size, data)     # jumps with them off, the firmware's vectors already in place.)

    def start(self, blocks: int = 20_000_000) -> str:
        """Run from the reset until the bootloader hands over to the firmware ("firmware"), stays where it is for
        good ("stuck": `forever` says where), or `blocks` code blocks are used up ("running"). An install of
        DeepCool's image is 2.5 million blocks at the usual tick, a third of that here."""
        outcome = self.run(blocks=blocks)
        if self.forever is not None:
            return "stuck"
        if self.handed_over is not None:
            return "firmware"
        return self.failed or ("running" if outcome.startswith("ran ") else outcome)

    def go_on(self) -> None:
        """After `start` said "firmware": let the firmware run (with `run`, or as an EmulatedCooler's machine)."""
        if self.handed_over is None:
            raise RuntimeError("the bootloader has not handed over to the firmware")
        self.stuck, self.blocks_per_tick = None, boot.BLOCKS_PER_TICK

    @property
    def said(self) -> list[str]:
        """The debug port's lines (some end with a carriage return only)."""
        text = self.console.decode("latin1").replace("\r\n", "\n").replace("\r", "\n")
        return [line.rstrip() for line in text.split("\n") if line.strip()]

    def firmware(self, length: int) -> bytes:
        """What the firmware's area holds now, from its start."""
        return bytes(self.uc.mem_read(boot.APP, length))

    def files(self) -> dict[str, bytes]:
        return fat.read(self.sd.raw())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bootloader", default=str(DEFAULT), help="the bootloader, as tools/fw/dump.py reads it out of a cooler")
    ap.add_argument("--installed", default=str(boot.DEFAULT_IMAGE), help="the firmware the chip runs before")
    ap.add_argument("--update", default="direct", help="the image on the card as FW_update.bin: a file, 'direct' (the "
                    "installed one with the direct drawing patch, the default), 'stock' (the installed one), 'none', "
                    "'empty' or 'folder'")
    ap.add_argument("--also", action="append", default=[], choices=(KEPT, BACKUP),
                    help="the card holds this file too, with the installed firmware in it")
    ap.add_argument("--erase-hangs", action="store_true", help="the chip's erase routine does not come back")
    a = ap.parse_args()
    for path in (a.bootloader, a.installed):
        if not Path(path).exists():
            print(f"{path} is not there (see the top of this file for where it comes from)")
            return 1
    installed = Path(a.installed).read_bytes()
    if a.update == "direct":
        update = firmware.direct_image(installed)
    elif a.update in ("stock", "none", "empty", "folder"):
        update = {"stock": installed, "empty": b""}.get(a.update)
    else:
        update = Path(a.update).read_bytes()
    files: dict[str, bytes] = {name: installed for name in a.also}
    if a.update == "folder":
        files[f"{UPDATE}/readme.txt"] = b"a folder where the update file should be"
    elif update is not None:
        files[UPDATE] = update
    m = Loader(Path(a.bootloader).read_bytes(), installed, card(files), fat.build({"ui.bin": uibin.stock()}),
               erase_hangs=a.erase_hangs)
    print("the card:", {name: len(content) for name, content in files.items()} or "empty")
    outcome = m.start()
    where = f" at {m.forever:#x}" if m.forever is not None else f" at {m.handed_over:#x}" if m.handed_over is not None else ""
    print(f"outcome: {outcome}{where} ({sum(m.blocks.values())} code blocks, {m.ticks} timer ticks)")
    said = m.said
    for i, line in enumerate(said):
        if 0 < i < len(said) - 1 and line.split(":")[0] == said[i - 1].split(":")[0] == said[i + 1].split(":")[0] \
                and ":" in line:
            if said[i - 1].split(":")[0] != said[i - 2].split(":")[0] if i > 1 else True:
                print("    | ...")
            continue
        print("    | " + line)
    if m.erased:
        print(f"erased: {len(m.erased)} sectors, {m.erased[0]:#x} to {m.erased[-1]:#x}")
    if m.written:
        print(f"written: {len(m.written)} pieces, {m.written[0][0]:#x} to {m.written[-1][0]:#x}, "
              f"{sum(n for _, n in m.written)} bytes")
    if not m.erased and not m.written:
        print("the chip's flash was not touched")
    now = m.firmware(max(len(update or b""), len(installed)))
    print("the firmware's area holds:", "the update" if update and now[:len(update)] == update and update != installed
          else "what was installed before" if now[:len(installed)] == installed else "neither whole")
    print("the card afterwards:", {name: len(content) for name, content in m.files().items()} or "empty")
    return 0


if __name__ == "__main__":
    sys.exit(main())

# DiskImager

![Python](https://img.shields.io/badge/Python-3.9%2B-blue) ![License](https://img.shields.io/badge/License-MIT-green) ![Tests](https://img.shields.io/badge/Tests-11%20passing-brightgreen)

I made this tool because of a simple problem. My other tool,
MagicCarver, recovers deleted files from a disk image — but first you
need that image, and the proper imaging tools are heavy to install.
So I wrote a small one myself.

DiskImager reads a USB, memory card, drive or file without changing
it, writes a raw `.img` copy, and works out the SHA-256 and MD5
hashes while it goes. When it finishes you also get a manifest file
and a log, so later you can prove the image is still exactly the same
as when you made it. If a block cannot be read (bad sector), it skips
it, fills that part with zeros, notes it in the log and keeps going
instead of stopping halfway.

## Screenshots

![DiskImager GUI](docs/gui.png)

![DiskImager terminal](docs/terminal.png)

## GUI (easy way)

If you don't like commands, just run:

```bash
python gui.py
```

Pick the source, pick where the image should be saved, press
**CREATE IMAGE**. You will see the progress, speed and time left.
There is also a **Verify image** button to check an image against its
manifest.

## Command line

```bash
# make a practice source file, so you can test safely first
python imager.py make-demo demo_source.bin

# image it
python imager.py image demo_source.bin demo.img

# check the image still matches its hashes
python imager.py verify demo.img

# see size, hashes and the rest of the manifest
python imager.py info demo.img
```

Useful options:

```bash
# split the image into 100MB parts (disk.img.001, disk.img.002, ...)
python imager.py image demo_source.bin disk.img --split 100MB

# smaller read blocks, handy for a drive with bad sectors
python imager.py image demo_source.bin disk.img --block-size 64KB

# overwrite an old image
python imager.py image demo_source.bin demo.img --force
```

Running the same `image` command again will refuse to overwrite
`demo.img`. Add `--force` when you really want to replace it.

Every image comes with two extra files next to it:
`demo.img.manifest.json` (machine-readable record: source, size,
hashes, times, bad blocks, segments) and `demo.img.log.txt` (the same
thing in plain text). Keep them with the image — `verify` needs the
manifest.

## Imaging a real USB / card / drive

Always save the image on a **different** drive than the one you are
imaging. Saving it on the same drive overwrites the very data you
want to keep.

### Kali / Linux

First check which device is which. Getting this wrong is the one
real way to lose data, so look carefully:

```bash
lsblk
sudo python3 imager.py image /dev/sdb usb.img
python3 imager.py verify usb.img
```

Replace `/dev/sdb` with your device from `lsblk` (for example
`/dev/sdb` is the whole USB, `/dev/sdb1` is just its first
partition). Root is needed to read a whole device.

### Windows

Open Command Prompt **as Administrator**, then use the physical
drive path. `PhysicalDrive1` is usually the first extra drive (USB
or card), `PhysicalDrive0` is normally your Windows drive — do not
image that one by mistake. You can check the numbers in Disk
Management (`diskmgmt.msc`).

```bat
python imager.py image \\.\PhysicalDrive1 usb.img
python imager.py verify usb.img
```

A single partition can be imaged with a path like `\\.\E:` instead.

## Then recover files with MagicCarver

Once you have the image, deleted photos, videos and documents can be
carved out of it with my other tool,
[MagicCarver](https://github.com/MalikAhsanRiaz/magiccarver):

```bash
python carver.py carve usb.img
```

One catch: a split image has no single `usb.img` file, only the
`.001`, `.002`, ... parts, so MagicCarver cannot open it directly.
Either image without `--split`, or join the parts back into one file
first (keep the manifest with the parts, `verify` still works on
them):

```bash
cat usb.img.001 usb.img.002 > usb-full.img   # add every part, in order
python carver.py carve usb-full.img
```

## Installation

DiskImager needs only Python 3.9 or newer. There are no extra
libraries to install.

### Windows

1. Install Python from [python.org](https://www.python.org/downloads/).
   During setup, tick **"Add Python to PATH"**.
2. On this GitHub page, click the green **Code** button, then
   **Download ZIP**.
3. Extract the ZIP file.
4. Open the extracted folder, click the address bar at the top, type
   `cmd` and press Enter. A black window will open in that folder.
5. Check Python is working:

   ```bat
   python --version
   ```

6. Run the GUI:

   ```bat
   python gui.py
   ```

   Or test it from the command line first:

   ```bat
   python imager.py make-demo demo_source.bin
   python imager.py image demo_source.bin demo.img
   python imager.py verify demo.img
   ```

### Kali / Linux

1. Open a terminal and clone the project:

   ```bash
   git clone https://github.com/MalikAhsanRiaz/diskimager.git
   cd diskimager
   ```

2. Check Python:

   ```bash
   python3 --version
   ```

3. Test it on the demo file:

   ```bash
   python3 imager.py make-demo demo_source.bin
   python3 imager.py image demo_source.bin demo.img
   python3 imager.py verify demo.img
   ```

4. For the GUI (needs a desktop session):

   ```bash
   python3 gui.py
   ```

5. Run the tests:

   ```bash
   python3 -m unittest discover tests
   ```

## Notes

- The source is opened read-only. This tool never writes to it.
- For serious forensic work, use a hardware write blocker as well.
  Software alone cannot stop the operating system from touching a
  drive when it is plugged in.
- Images are raw `.img` files. They work with MagicCarver, Autopsy,
  PhotoRec and most other tools, but this is not the E01/AFF format
  that FTK Imager can also make.
- Bad blocks are filled with zeros and listed in the manifest, so
  offsets in the image still line up with the original drive.
- For a real device keep `--block-size` a multiple of 512 (the
  defaults and examples here are). Odd sizes can fail on raw drives
  even though they work on plain files.
- The GUI asks before overwriting an existing image; the command
  line refuses unless you pass `--force`.
- Only image your own devices, or devices you have permission for.

Made by Malik Ahsan Riaz.
Portfolio: https://malikahsanriaz.github.io

MIT License.

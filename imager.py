"""DiskImager - make a raw disk image with hashes, like the pros do.

I built this as a companion to MagicCarver. MagicCarver recovers files
from a disk image, but first you need that image. This tool makes it:
it reads a drive, USB, memory card or file read-only, writes a raw
.img copy, and hashes everything with SHA-256 and MD5 while it works
so you can prove later that the image was not changed.

Usage:
    python imager.py make-demo demo_source.bin
    python imager.py image demo_source.bin demo.img
    python imager.py verify demo.img
    python imager.py info demo.img
"""
import argparse
import hashlib
import json
import glob
import os
import random
import sys
import time
from datetime import datetime, timezone

__version__ = "1.0.0"

DEFAULT_BLOCK_SIZE = 1024 * 1024  # 1 MiB


def parse_size(text):
    """Turn '100MB', '4KB', '1GB' or a plain number into bytes."""
    if isinstance(text, (int, float)):
        return int(text)
    text = str(text).strip().upper().replace(" ", "")
    units = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3,
             "TB": 1024 ** 4, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}
    for suffix in sorted(units, key=len, reverse=True):
        if text.endswith(suffix):
            number = text[: -len(suffix)]
            try:
                return int(float(number) * units[suffix])
            except ValueError:
                break
    try:
        return int(text)
    except ValueError:
        raise ValueError(
            "size samajh nahi aya: %r (misal: 64KB, 100MB, 1GB)" % text)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _source_size(fh, source):
    """Size of a file or device, best effort. 0 means unknown."""
    try:
        size = os.fstat(fh.fileno()).st_size
        if size > 0:
            return size
    except (OSError, AttributeError, ValueError):
        pass
    try:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(0)
        return size
    except (OSError, AttributeError, ValueError):
        pass
    try:
        return os.path.getsize(source)
    except OSError:
        return 0


class _SegmentWriter:
    """Writes the image, rolling over to a new segment when asked."""

    def __init__(self, destination, split_bytes=None):
        self.destination = destination
        self.split_bytes = split_bytes
        self.segments = []
        self._fh = None
        self._seg_sha = None
        self._seg_md5 = None
        self._seg_size = 0
        self._open_next()

    def _segment_path(self, index):
        if not self.split_bytes:
            return self.destination
        return "%s.%03d" % (self.destination, index)

    def _open_next(self):
        index = len(self.segments) + 1
        path = self._segment_path(index)
        self._fh = open(path, "wb")
        self._seg_sha = hashlib.sha256()
        self._seg_md5 = hashlib.md5()
        self._seg_size = 0
        self._current = {"file": os.path.basename(path), "path": path,
                         "size": 0, "sha256": None, "md5": None}

    def _close_current(self):
        if self._fh is None:
            return
        self._fh.close()
        self._fh = None
        self._current["size"] = self._seg_size
        self._current["sha256"] = self._seg_sha.hexdigest()
        self._current["md5"] = self._seg_md5.hexdigest()
        self.segments.append(self._current)

    def write(self, data):
        view = memoryview(data)
        while len(view):
            if self.split_bytes:
                room = self.split_bytes - self._seg_size
                if room <= 0:
                    self._close_current()
                    self._open_next()
                    room = self.split_bytes
                chunk = view[:room]
            else:
                chunk = view
            self._fh.write(chunk)
            self._seg_sha.update(chunk)
            self._seg_md5.update(chunk)
            self._seg_size += len(chunk)
            view = view[len(chunk):]

    def close(self):
        self._close_current()
        return self.segments


def manifest_paths(destination):
    return destination + ".manifest.json", destination + ".log.txt"


def create_image(source, destination, block_size=DEFAULT_BLOCK_SIZE,
                 split_bytes=None, progress=None, force=False,
                 compute_sha256=True, compute_md5=True, _open=open):
    """Image `source` (file or device) to `destination`, read-only.

    Returns the manifest dict. Also writes <destination>.manifest.json
    and <destination>.log.txt next to the image. The source is only
    ever opened for reading, never written to.
    """
    block_size = parse_size(block_size)
    if block_size <= 0:
        raise ValueError("block size must be positive")
    if split_bytes:
        split_bytes = parse_size(split_bytes)
        if split_bytes <= 0:
            raise ValueError("split size must be positive")
    # realpath + samefile so a symlink/hardlink to the source is caught
    # too: imaging a file onto itself would truncate the source to zero.
    if os.path.realpath(source) == os.path.realpath(destination):
        raise ValueError("destination must not be the same as the source")
    if os.path.exists(source) and os.path.exists(destination) \
            and os.path.samefile(source, destination):
        raise ValueError("destination must not be the same as the source")

    manifest_json, log_txt = manifest_paths(destination)
    # Old split segments count as existing output too, whichever mode
    # this run uses, so a re-image never leaves stale .002/.003 parts
    # from a bigger earlier image sitting next to the new one.
    old_segments = sorted(
        path for path in glob.glob(glob.escape(destination) + ".[0-9][0-9][0-9]"))
    targets = [destination, manifest_json, log_txt] + old_segments
    if not force:
        for target in targets:
            if os.path.exists(target):
                raise FileExistsError(
                    "%s already exists (use --force to overwrite)" % target)
    # (Old outputs are removed later, after the source is open, so a
    # missing source cannot delete a good earlier image.)

    parent = os.path.dirname(os.path.abspath(destination))
    os.makedirs(parent, exist_ok=True)

    started = _now()
    start_time = time.monotonic()
    sha = hashlib.sha256() if compute_sha256 else None
    md5 = hashlib.md5() if compute_md5 else None
    bad_offsets = []
    bad_bytes = 0
    written = 0

    with _open(source, "rb") as src:
        total = _source_size(src, source)
        if force:
            for target in targets:
                if os.path.isfile(target):
                    os.remove(target)
        writer = _SegmentWriter(destination, split_bytes)
        try:
            offset = 0
            while True:
                if total and offset >= total:
                    break
                want = block_size
                if total:
                    want = min(want, total - offset)
                try:
                    data = src.read(want)
                    # Some devices hand back short reads; keep filling
                    # the block until it is full or we hit the end.
                    while data and len(data) < want:
                        more = src.read(want - len(data))
                        if not more:
                            break
                        data += more
                except OSError:
                    # Bad sector / unreadable block: zero-fill it, log
                    # it, and keep going like a real imager does.
                    data = b"\x00" * want
                    bad_offsets.append(offset)
                    bad_bytes += want
                    try:
                        src.seek(offset + want)
                    except OSError:
                        pass
                if not data:
                    break
                if len(data) < want and total and offset + len(data) < total:
                    # Short read before the expected end: pad with zeros
                    # so offsets in the image still match the source.
                    pad = want - len(data)
                    bad_offsets.append(offset + len(data))
                    bad_bytes += pad
                    data = data + b"\x00" * pad
                writer.write(data)
                if sha:
                    sha.update(data)
                if md5:
                    md5.update(data)
                written += len(data)
                offset += len(data)
                if progress:
                    elapsed = max(time.monotonic() - start_time, 1e-9)
                    speed = written / elapsed
                    eta = ((total - written) / speed
                           if total and speed > 0 else None)
                    progress({
                        "bytes_done": written,
                        "total": total,
                        "percent": (100.0 * written / total) if total else None,
                        "speed_mbps": speed / (1024 * 1024),
                        "eta_seconds": eta,
                        "bad_blocks": len(bad_offsets),
                    })
                if len(data) < want:
                    break
        finally:
            segments = writer.close()

    duration = time.monotonic() - start_time
    manifest = {
        "tool": "DiskImager",
        "version": __version__,
        "source": str(source),
        "destination": str(destination),
        "source_size": total,
        "image_size": written,
        "sha256": sha.hexdigest() if sha else None,
        "md5": md5.hexdigest() if md5 else None,
        "block_size": block_size,
        "split_bytes": split_bytes,
        "segments": [{k: seg[k] for k in ("file", "size", "sha256", "md5")}
                     for seg in segments],
        "bad_blocks": len(bad_offsets),
        "bad_bytes": bad_bytes,
        "bad_offsets": bad_offsets,
        "started_at": started,
        "finished_at": _now(),
        "duration_seconds": round(duration, 3),
        "average_speed_mbps": round(
            written / max(duration, 1e-9) / (1024 * 1024), 3),
    }
    with open(manifest_json, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")
    with open(log_txt, "w", encoding="utf-8") as fh:
        fh.write(_log_text(manifest))
    manifest["manifest_file"] = manifest_json
    manifest["log_file"] = log_txt
    return manifest


def _log_text(m):
    lines = [
        "DiskImager %s - imaging log" % m["version"],
        "=" * 44,
        "Source:       %s" % m["source"],
        "Destination:  %s" % m["destination"],
        "Started:      %s" % m["started_at"],
        "Finished:     %s" % m["finished_at"],
        "Image size:   %d bytes" % m["image_size"],
        "Block size:   %d bytes" % m["block_size"],
        "SHA-256:      %s" % (m["sha256"] or "(not computed)"),
        "MD5:          %s" % (m["md5"] or "(not computed)"),
        "Bad blocks:   %d (%d bytes zero-filled)"
        % (m["bad_blocks"], m["bad_bytes"]),
    ]
    if m["bad_offsets"]:
        lines.append("Bad offsets:  %s"
                     % ", ".join(hex(o) for o in m["bad_offsets"][:50]))
    if m["split_bytes"]:
        lines.append("Split size:   %d bytes" % m["split_bytes"])
        for seg in m["segments"]:
            lines.append("Segment:      %s  %d bytes  sha256=%s"
                         % (seg["file"], seg["size"], seg["sha256"]))
    lines.append("Average speed: %.2f MB/s" % m["average_speed_mbps"])
    lines.append("")
    lines.append("Verify later with:  python imager.py verify %s"
                 % m["destination"])
    lines.append("Recover files from it with MagicCarver:")
    lines.append("  python carver.py carve %s" % m["destination"])
    return "\n".join(lines) + "\n"


def load_manifest(image):
    """Find and load the manifest for an image (or a manifest path)."""
    candidates = [image, image + ".manifest.json"]
    for path in candidates:
        if path.endswith(".json") and os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                return json.load(fh), path
    raise FileNotFoundError(
        "no manifest found for %s (looked for %s)"
        % (image, image + ".manifest.json"))


def _image_files(image, manifest):
    """The actual files that hold the image bytes, in order."""
    if manifest.get("split_bytes") and manifest.get("segments"):
        base = os.path.dirname(os.path.abspath(image))
        return [os.path.join(base, seg["file"])
                for seg in manifest["segments"]]
    return [image]


def hash_image(image, manifest=None, block_size=DEFAULT_BLOCK_SIZE):
    """Re-hash an image (joining split segments) and return the result."""
    if manifest is None:
        manifest, _ = load_manifest(image)
    sha = hashlib.sha256()
    md5 = hashlib.md5()
    size = 0
    for path in _image_files(image, manifest):
        with open(path, "rb") as fh:
            while True:
                data = fh.read(block_size)
                if not data:
                    break
                sha.update(data)
                md5.update(data)
                size += len(data)
    return {"size": size, "sha256": sha.hexdigest(), "md5": md5.hexdigest()}


def verify_image(image):
    """Check an image against its manifest. Returns (ok, details)."""
    manifest, manifest_file = load_manifest(image)
    actual = hash_image(image, manifest)
    checks = {}
    checks["size"] = actual["size"] == manifest["image_size"]
    if manifest.get("sha256"):
        checks["sha256"] = actual["sha256"] == manifest["sha256"]
    if manifest.get("md5"):
        checks["md5"] = actual["md5"] == manifest["md5"]
    details = {
        "ok": all(checks.values()),
        "checks": checks,
        "expected": {"size": manifest["image_size"],
                     "sha256": manifest.get("sha256"),
                     "md5": manifest.get("md5")},
        "actual": actual,
        "manifest_file": manifest_file,
        "manifest": manifest,
    }
    return details["ok"], details


def make_demo(path, size=2 * 1024 * 1024):
    """Create a demo source file so anyone can test imaging + verify."""
    rng = random.Random(42)
    header = (b"DiskImager demo source. Image me, verify me, then carve "
              b"me with MagicCarver.\n")
    with open(path, "wb") as fh:
        fh.write(header)
        remaining = size - len(header)
        while remaining > 0:
            chunk = bytes(rng.getrandbits(8)
                          for _ in range(min(remaining, 65536)))
            fh.write(chunk)
            remaining -= len(chunk)
    return path


def _print_progress(info):
    percent = info["percent"]
    eta = info["eta_seconds"]
    eta_text = "--:--" if eta is None else "%02d:%02d" % (
        int(eta) // 60, int(eta) % 60)
    percent_text = "  ? %" if percent is None else "%5.1f%%" % percent
    sys.stdout.write(
        "\rImaging... %s  %.2f MB/s  ETA %s  bad blocks: %d   "
        % (percent_text, info["speed_mbps"], eta_text, info["bad_blocks"]))
    sys.stdout.flush()


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="imager.py",
        description="DiskImager - raw disk imaging with SHA-256/MD5 hashes")
    parser.add_argument("--version", action="version",
                        version="DiskImager %s" % __version__)
    sub = parser.add_subparsers(dest="command")

    p_image = sub.add_parser("image", help="create a raw .img from a file/device")
    p_image.add_argument("source", help="file, USB or drive to image (read-only)")
    p_image.add_argument("destination", help="where to write the .img")
    p_image.add_argument("--block-size", default="1MB",
                         help="read block size, e.g. 512KB, 1MB (default 1MB)")
    p_image.add_argument("--split", default=None,
                         help="split image into parts, e.g. --split 100MB")
    p_image.add_argument("--force", action="store_true",
                         help="overwrite the destination if it exists")

    p_verify = sub.add_parser("verify", help="re-hash an image and compare "
                                             "with its manifest")
    p_verify.add_argument("image")

    p_info = sub.add_parser("info", help="show image size, hashes and manifest")
    p_info.add_argument("image")

    p_demo = sub.add_parser("make-demo", help="create a demo source file")
    p_demo.add_argument("path", nargs="?", default="demo_source.bin")
    p_demo.add_argument("--size", default="2MB")

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2

    try:
        if args.command == "make-demo":
            make_demo(args.path, parse_size(args.size))
            print("Demo source: %s (%d bytes)"
                  % (args.path, os.path.getsize(args.path)))
            print("Now image it:  python imager.py image %s demo.img"
                  % args.path)
            return 0

        if args.command == "image":
            print("Source (read-only): %s" % args.source)
            print("Destination:        %s" % args.destination)
            manifest = create_image(
                args.source, args.destination,
                block_size=args.block_size, split_bytes=args.split,
                progress=_print_progress, force=args.force)
            print()
            print("Done. Image size: %d bytes" % manifest["image_size"])
            print("SHA-256: %s" % manifest["sha256"])
            print("MD5:     %s" % manifest["md5"])
            print("Bad blocks skipped: %d" % manifest["bad_blocks"])
            if manifest["split_bytes"]:
                print("Segments: %s" % ", ".join(
                    seg["file"] for seg in manifest["segments"]))
            print("Manifest: %s" % manifest["manifest_file"])
            print("Log:      %s" % manifest["log_file"])
            print("Verify:   python imager.py verify %s" % args.destination)
            return 0

        if args.command == "verify":
            ok, details = verify_image(args.image)
            for name, passed in details["checks"].items():
                print("%-8s %s" % (name.upper(), "OK" if passed else "MISMATCH"))
            print("Expected SHA-256: %s" % details["expected"]["sha256"])
            print("Actual   SHA-256: %s" % details["actual"]["sha256"])
            print("VERIFY %s" % ("PASSED - image is unchanged" if ok
                                 else "FAILED - image does not match manifest"))
            return 0 if ok else 1

        if args.command == "info":
            manifest, manifest_file = load_manifest(args.image)
            print(_log_text(manifest), end="")
            print("Manifest file: %s" % manifest_file)
            return 0
    except (OSError, ValueError) as exc:
        print("Error: %s" % exc, file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())

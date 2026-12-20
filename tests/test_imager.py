import hashlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from imager import (create_image, hash_image, make_demo, parse_size,
                    verify_image)


class FakeBadSource(io.BytesIO):
    """A source where one block cannot be read (bad sector)."""

    def __init__(self, data, bad_offset, block_size):
        super().__init__(data)
        self.bad_offset = bad_offset
        self.block_size = block_size
        self.failed = False

    def read(self, size=-1):
        if (not self.failed and self.tell() == self.bad_offset):
            self.failed = True
            raise OSError("simulated bad sector")
        return super().read(size)


class TestDiskImager(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, name):
        return os.path.join(self.dir, name)

    def write_source(self, name="source.bin", size=300_000):
        data = bytes((i * 7) % 256 for i in range(size))
        with open(self.path(name), "wb") as fh:
            fh.write(data)
        return data

    def test_parse_size(self):
        self.assertEqual(parse_size("100MB"), 100 * 1024 * 1024)
        self.assertEqual(parse_size("512KB"), 512 * 1024)
        self.assertEqual(parse_size("1GB"), 1024 ** 3)
        self.assertEqual(parse_size("2048"), 2048)
        self.assertEqual(parse_size(4096), 4096)

    def test_imaging_roundtrip_hash_match(self):
        data = self.write_source()
        manifest = create_image(self.path("source.bin"),
                                self.path("disk.img"), block_size="64KB")
        with open(self.path("disk.img"), "rb") as fh:
            self.assertEqual(fh.read(), data)
        self.assertEqual(manifest["sha256"],
                         hashlib.sha256(data).hexdigest())
        self.assertEqual(manifest["md5"], hashlib.md5(data).hexdigest())
        self.assertEqual(manifest["image_size"], len(data))
        self.assertEqual(manifest["bad_blocks"], 0)
        self.assertTrue(os.path.isfile(self.path("disk.img.manifest.json")))
        self.assertTrue(os.path.isfile(self.path("disk.img.log.txt")))
        with open(self.path("disk.img.manifest.json")) as fh:
            saved = json.load(fh)
        self.assertEqual(saved["sha256"], manifest["sha256"])

    def test_verify_passes_then_fails_on_tamper(self):
        self.write_source()
        create_image(self.path("source.bin"), self.path("disk.img"))
        ok, _ = verify_image(self.path("disk.img"))
        self.assertTrue(ok)
        with open(self.path("disk.img"), "r+b") as fh:
            fh.seek(100)
            fh.write(b"X")
        ok, details = verify_image(self.path("disk.img"))
        self.assertFalse(ok)
        self.assertFalse(details["checks"]["sha256"])

    def test_split_and_manifest(self):
        data = self.write_source(size=250_000)
        manifest = create_image(self.path("source.bin"),
                                self.path("disk.img"), block_size="64KB",
                                split_bytes="100KB")
        self.assertGreater(len(manifest["segments"]), 1)
        joined = b""
        for seg in manifest["segments"]:
            seg_path = self.path(seg["file"])
            self.assertTrue(os.path.isfile(seg_path))
            self.assertLessEqual(seg["size"], 100 * 1024)
            with open(seg_path, "rb") as fh:
                joined += fh.read()
        self.assertEqual(joined, data)
        ok, _ = verify_image(self.path("disk.img"))
        self.assertTrue(ok)

    def test_bad_sector_is_zero_filled_and_logged(self):
        block = 64 * 1024
        data = self.write_source(size=block * 4)
        fake = FakeBadSource(data, bad_offset=block, block_size=block)

        def fake_open(path, mode):
            return fake

        manifest = create_image(self.path("source.bin"),
                                self.path("disk.img"), block_size=block,
                                _open=fake_open)
        self.assertEqual(manifest["bad_blocks"], 1)
        self.assertEqual(manifest["bad_bytes"], block)
        self.assertEqual(manifest["bad_offsets"], [block])
        with open(self.path("disk.img"), "rb") as fh:
            image = fh.read()
        self.assertEqual(len(image), len(data))
        self.assertEqual(image[:block], data[:block])
        self.assertEqual(image[block:block * 2], b"\x00" * block)
        self.assertEqual(image[block * 2:], data[block * 2:])
        ok, _ = verify_image(self.path("disk.img"))
        self.assertTrue(ok)

    def test_make_demo_then_image_and_verify(self):
        make_demo(self.path("demo_source.bin"), size=512 * 1024)
        manifest = create_image(self.path("demo_source.bin"),
                                self.path("demo.img"))
        self.assertEqual(manifest["image_size"], 512 * 1024)
        ok, _ = verify_image(self.path("demo.img"))
        self.assertTrue(ok)
        actual = hash_image(self.path("demo.img"))
        self.assertEqual(actual["sha256"], manifest["sha256"])

    def test_refuses_to_overwrite_and_same_path(self):
        self.write_source()
        create_image(self.path("source.bin"), self.path("disk.img"))
        with self.assertRaises(FileExistsError):
            create_image(self.path("source.bin"), self.path("disk.img"))
        with self.assertRaises(ValueError):
            create_image(self.path("source.bin"), self.path("source.bin"),
                         force=True)

    def test_progress_callback_reports_percent_and_speed(self):
        self.write_source()
        seen = []
        create_image(self.path("source.bin"), self.path("disk.img"),
                     block_size="64KB", progress=seen.append)
        self.assertTrue(seen)
        self.assertEqual(seen[-1]["percent"], 100.0)
        self.assertIn("speed_mbps", seen[-1])
        self.assertIn("eta_seconds", seen[-1])

    def test_symlink_to_source_is_refused(self):
        self.write_source()
        link = self.path("link.bin")
        try:
            os.symlink(self.path("source.bin"), link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        with self.assertRaises(ValueError):
            create_image(self.path("source.bin"), link, force=True)
        self.assertGreater(os.path.getsize(self.path("source.bin")), 0)

    def test_force_reimage_leaves_no_stale_segments(self):
        self.write_source(size=250_000)
        create_image(self.path("source.bin"), self.path("disk.img"),
                     split_bytes="100KB")
        self.assertTrue(os.path.isfile(self.path("disk.img.003")))
        # Re-image something small over it, without splitting this time.
        self.write_source(name="small.bin", size=100)
        create_image(self.path("small.bin"), self.path("disk.img"),
                     force=True)
        self.assertTrue(os.path.isfile(self.path("disk.img")))
        for stale in ("disk.img.001", "disk.img.002", "disk.img.003"):
            self.assertFalse(os.path.exists(self.path(stale)), stale)
        ok, _ = verify_image(self.path("disk.img"))
        self.assertTrue(ok)

    def test_bad_size_text_is_a_clear_error(self):
        with self.assertRaises(ValueError):
            parse_size("banana")
        with self.assertRaises(ValueError):
            create_image(self.path("source.bin"), self.path("disk.img"),
                         split_bytes="banana")


if __name__ == "__main__":
    unittest.main()

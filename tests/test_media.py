import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from works_radar.core import Archive
from works_radar.links import SourceError
from works_radar.media import attach, copy_media, queue, work_once


class Media(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name)
        self.name = "7000000000000052000"
        self.a = Archive(self.base / "archive")
        self.addCleanup(self.a.close)
        self.k = self.a.add("https://www.douyin.com/user/test_media")
        self.a.sync(
            self.k, [{"items": [{"id": self.name, "title": "title only"}], "displayed": 1, "end": True}]
        )
        p = patch.dict(os.environ, RADAR_RESERVE_MB="0", RADAR_QUOTA_MB="8", RADAR_MAX_FILE_MB="8")
        p.start()
        self.addCleanup(p.stop)

    def test_media_limit(self):
        path = self.base / "file"
        with self.assertRaisesRegex(SourceError, "file_too_large"):
            copy_media(BytesIO(b""), path, self.a, True, 12000000)
        self.assertFalse(path.exists())
        with patch.dict(os.environ, RADAR_QUOTA_MB="0"):
            with self.assertRaisesRegex(SourceError, "quota"):
                copy_media(BytesIO(b""), path, self.a, True, 80)
        self.assertFalse(path.exists())

    def test_cleanup_only_targeted_stale_input(self):
        from works_radar.media import clear_abandoned_scratch

        d = self.a.root / "scratch"
        for name in ("job-a1b2c3d4", "job-z1w2c3d4", "other"):
            p = d / name
            p.mkdir(parents=True)
            (p / "input.mp4").write_bytes(b"fixture")
        (d / "job-z1w2c3d4" / "keep.txt").write_text("fixture")
        clear_abandoned_scratch(self.a)
        self.assertFalse((d / "job-a1b2c3d4").exists())
        self.assertTrue((d / "job-z1w2c3d4" / "input.mp4").exists())
        self.assertTrue((d / "other" / "input.mp4").exists())

    def test_title_alone(self):
        self.assertFalse(self.a.items(self.k)[0]["transcript"])
        with self.assertRaises(ValueError):
            queue(self.a, self.k)
        with self.assertRaisesRegex(SourceError, "consent_required"):
            attach(self.a, self.k, self.name, allow_online=True)
        attach(self.a, self.k, self.name, transcript="verified", source="subtitle")
        self.assertEqual(self.a.items(self.k)[0]["transcript"], "verified")

    def test_verification_pauses_media(self):
        self.a.configure(self.k, mode="text_video", consent=True)
        self.assertEqual(queue(self.a, self.k), 1)
        with (
            patch.dict(os.environ, RADAR_MODEL="fixture"),
            patch("works_radar.media.fetch_item", side_effect=SourceError("verification_required")) as read,
        ):
            self.assertEqual(work_once(self.a)["reason"], "verification_required")
            self.assertIsNone(work_once(self.a))
            read.assert_called_once()
        self.assertEqual(self.a.profile(self.k)["media_paused"], "verification_required")
        self.assertFalse(list(self.a.root.rglob("*.mp4")))

    @unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "Requires FFmpeg")
    def test_file_modes(self):
        src = self.base / "fixture.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=160x120:r=5",
                "-t",
                "1",
                "-threads",
                "1",
                "-c:v",
                "mpeg4",
                str(src),
            ],
            check=True,
            timeout=20,
        )
        sha = hashlib.sha256(src.read_bytes()).hexdigest()
        self.a.configure(self.k, consent=True)
        with patch(
            "works_radar.media.recognize", return_value={"text": "synthetic speech", "segments": []}
        ):
            r = attach(self.a, self.k, self.name, file=src)
        self.assertFalse(r["retained"])
        self.assertFalse(list(self.a.root.rglob("*.mp4")))
        self.a.configure(self.k, mode="text_video")
        with patch.dict(os.environ, RADAR_QUOTA_MB="0"):
            with self.assertRaisesRegex(SourceError, "quota"):
                attach(self.a, self.k, self.name, file=src)
        self.assertEqual(self.a.items(self.k)[0]["transcript"], "synthetic speech")
        r = attach(self.a, self.k, self.name, file=src)
        self.assertTrue(r["retained"])
        self.assertEqual(r["media_hash"], sha)
        self.a.configure(self.k, mode="text")
        self.assertEqual(len(list(self.a.root.rglob("*.mp4"))), 1)
        self.assertFalse(list((self.a.root / "scratch").iterdir()))

"""Checks for the camera feed and the hardware list. No camera, Pi or key is needed.

  cd extras/monitor && .venv/bin/python -m unittest discover -s tests -v

The last test runs the Pi side and the dashboard side against a real Postgres. It is skipped unless
MONITOR_TEST_PG_URL names a throwaway database (never the one the Pi publishes to), for example:

  docker run -d --rm --name cam-test -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:18-alpine
  MONITOR_TEST_PG_URL=postgresql://postgres:test@127.0.0.1:55432/postgres .venv/bin/python -m unittest discover -s tests -v
"""
import base64
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

import camera  # noqa: E402
import hardware  # noqa: E402

# A complete 32 x 16 JPEG picture.
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDACgcHiMeGSgjISMtKygwPGRBPDc3PHtYXUlkkYCZlo+AjIqgtObDoKrarYqMyP/L2u71"
    "////m8H////6/+b9//j/wAALCAAQACABAREA/8QAFgABAQEAAAAAAAAAAAAAAAAABAUD/8QAIxAAAgECBAcAAAAAAAAAAAAAAgMA"
    "AQQTIjJxBREUQYHR8P/aAAgBAQAAPwCcoY1Qxihml2/pbQmU11yhvX7nJChjVDGqGSOKPx7vDHQrLTfv68T/2Q==")

# Writes the picture above again and again, the way rpicam-vid writes its pictures.
WRITER = ("import sys, time, base64\nd = base64.b64decode(%r)\n"
          "while True:\n    sys.stdout.buffer.write(d); sys.stdout.buffer.flush(); time.sleep(0.05)\n"
          % base64.b64encode(JPEG).decode())


def wait_for(check, seconds, step=0.1):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(step)
    return check()


class Pictures(unittest.TestCase):
    def test_pictures_are_cut_out_of_a_stream(self):
        buf = bytearray(JPEG * 3)
        found = camera.take_pictures(buf)
        self.assertEqual([p for p, _ in found], [JPEG] * 3)
        self.assertEqual([size for _, size in found], [(32, 16)] * 3)
        self.assertEqual(len(buf), 0)

    def test_pictures_arriving_in_small_pieces(self):
        stream, buf, found = JPEG * 4, bytearray(), []
        for i in range(0, len(stream), 7):
            buf += stream[i:i + 7]
            found += camera.take_pictures(buf)
        self.assertEqual([p for p, _ in found], [JPEG] * 4)

    def test_an_unfinished_picture_waits_for_the_rest(self):
        buf = bytearray(JPEG + JPEG[:100])
        self.assertEqual(len(camera.take_pictures(buf)), 1)
        self.assertEqual(bytes(buf), JPEG[:100])
        buf += JPEG[100:]
        self.assertEqual([p for p, _ in camera.take_pictures(buf)], [JPEG])

    def test_other_bytes_between_pictures_are_skipped(self):
        buf = bytearray(b"hello\xff" + JPEG + b"\x00\xd9\xffnoise" + JPEG + b"\xff")
        self.assertEqual([p for p, _ in camera.take_pictures(buf)], [JPEG] * 2)
        self.assertEqual(bytes(buf), b"\xff")       # possibly the first half of the next start marker

    def test_an_end_marker_inside_the_header_does_not_end_the_picture(self):
        # an APP1 block holding a small picture of its own (a thumbnail), as still cameras write
        block = b"Exif\x00\x00" + JPEG
        with_thumbnail = JPEG[:2] + b"\xff\xe1" + (len(block) + 2).to_bytes(2, "big") + block + JPEG[2:]
        buf = bytearray(with_thumbnail * 2)
        found = camera.take_pictures(buf)
        self.assertEqual([p for p, _ in found], [with_thumbnail] * 2)
        self.assertEqual(found[0][1], (32, 16))

    def test_a_start_marker_that_is_not_a_picture_is_dropped(self):
        buf = bytearray(b"\xff\xd8 not a picture at all " + JPEG)
        self.assertEqual([p for p, _ in camera.take_pictures(buf)], [JPEG])

    def test_bytes_that_never_become_a_picture_do_not_pile_up(self):
        buf = bytearray(b"\xff\xd8\xff\xe0\xff\xff" + b"\x00" * (camera.MAX_PICTURE + 10))
        camera.take_pictures(buf)
        self.assertLess(len(buf), 8)


class Command(unittest.TestCase):
    def setUp(self):
        self.saved = os.environ.pop("MONITOR_CAMERA_CMD", None)

    def tearDown(self):
        os.environ.pop("MONITOR_CAMERA_CMD", None)
        if self.saved is not None:
            os.environ["MONITOR_CAMERA_CMD"] = self.saved

    def test_own_command_is_used_as_written(self):
        os.environ["MONITOR_CAMERA_CMD"] = "my-camera --size '640 360' -o -"
        self.assertEqual(camera.camera_command(), ["my-camera", "--size", "640 360", "-o", "-"])

    def test_rpicam_command(self):
        real = camera.shutil.which
        camera.shutil.which = lambda name: "/usr/bin/" + name if name == "rpicam-vid" else None
        try:
            full, short = camera.camera_command(), camera.camera_command(simple=True)
        finally:
            camera.shutil.which = real
        self.assertEqual(short, ["/usr/bin/rpicam-vid", "-t", "0", "-n", "--codec", "mjpeg",
                                 "--width", str(camera.WIDTH), "--height", str(camera.HEIGHT), "-o", "-"])
        self.assertEqual(full[:len(short)], short)
        self.assertIn("--framerate", full)

    def test_no_camera_program(self):
        real = camera.shutil.which
        camera.shutil.which = lambda name: None
        try:
            self.assertIsNone(camera.camera_command())
        finally:
            camera.shutil.which = real

    def test_capture_keeps_the_newest_picture(self):
        os.environ["MONITOR_CAMERA_CMD"] = "%s -c %s" % (camera.shlex.quote(sys.executable), camera.shlex.quote(WRITER))
        cap = camera.Capture()
        cap.start()
        try:
            self.assertTrue(wait_for(lambda: cap.newest()[0] >= 3, 10), "no pictures arrived")
            count, picture, size = cap.newest()
            self.assertEqual((picture, size), (JPEG, (32, 16)))
            self.assertTrue(cap.running())
            self.assertGreater(cap.picture_at, 0)
        finally:
            cap.stop()
        self.assertFalse(cap.started)
        self.assertIsNone(cap.newest()[1])

    def test_a_failing_command_says_why(self):
        script = "import sys; sys.stderr.write('ERROR: *** no cameras available ***\\n'); sys.exit(3)"
        os.environ["MONITOR_CAMERA_CMD"] = "%s -c %s" % (camera.shlex.quote(sys.executable), camera.shlex.quote(script))
        cap = camera.Capture()
        cap.start()
        try:
            self.assertTrue(wait_for(lambda: not cap.running(), 10))
            self.assertIn("no cameras available", cap.problem())
            self.assertIn("exit code 3", cap.problem())
            self.assertEqual(cap.picture_at, 0)
        finally:
            cap.stop()


class WhoMaySeeTheFeed(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os.environ.pop(k, None) for k in ("MONITOR_PG_URL", "MONITOR_CAMERA_ALLOW_LAN")}
        os.environ["MONITOR_PG_URL"] = "postgresql://example.invalid/db"

    def tearDown(self):
        for k, v in self.saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    def test_the_machine_itself(self):
        for host in ("localhost:8090", "127.0.0.1:8090", "localhost", "[::1]:8080"):
            self.assertIsNone(camera.refusal("127.0.0.1", host, "same-origin"), host)
        self.assertIsNone(camera.refusal("127.0.0.1", "localhost:8090", ""))        # curl sends no such header
        self.assertIsNone(camera.refusal("::1", "localhost:8090", "none"))          # typed into the address bar

    def test_other_devices_are_refused(self):
        self.assertEqual(camera.refusal("192.168.0.7", "192.168.0.5:8080", "same-origin"), "lan")
        # a proxy on the machine passes a visitor on: the client is local, the name asked for is not
        self.assertEqual(camera.refusal("127.0.0.1", "pi.example.org", "same-origin"), "lan")

    def test_another_website_cannot_switch_the_camera_on(self):
        self.assertEqual(camera.refusal("127.0.0.1", "localhost:8090", "cross-site"), "lan")
        self.assertEqual(camera.refusal("127.0.0.1", "localhost:8090", "same-site"), "lan")
        os.environ["MONITOR_CAMERA_ALLOW_LAN"] = "1"
        self.assertEqual(camera.refusal("192.168.0.7", "192.168.0.5:8080", "cross-site"), "lan")

    def test_the_whole_network_when_asked_for(self):
        os.environ["MONITOR_CAMERA_ALLOW_LAN"] = "1"
        self.assertIsNone(camera.refusal("192.168.0.7", "192.168.0.5:8080", "same-origin"))

    def test_no_database_no_feed(self):
        os.environ["MONITOR_PG_URL"] = ""
        self.assertEqual(camera.refusal("127.0.0.1", "localhost:8090", "same-origin"), "no_database")

    def test_nobody_watching_is_off(self):
        self.assertEqual(camera.Hub().status()["state"], "off")


class Hardware(unittest.TestCase):
    def test_the_list_has_the_shape_the_page_expects(self):
        found = hardware.inventory()
        self.assertIsInstance(found["model"], str)
        titles = [g["title"] for g in found["groups"]]
        for always in ("Cameras", "USB devices", "Serial ports"):
            self.assertIn(always, titles)
        for g in found["groups"]:
            self.assertTrue(all(isinstance(i, str) for i in g["items"]))

    def test_a_reader_that_fails_is_left_out(self):
        saved = hardware._GROUPS

        def broken():
            raise RuntimeError("no such list")

        hardware._GROUPS = (("Broken", broken, True), ("Fine", lambda: ["one"], False))
        try:
            found = hardware.inventory()
        finally:
            hardware._GROUPS = saved
        self.assertEqual(found["groups"], [{"title": "Broken", "items": []}, {"title": "Fine", "items": ["one"]}])

    def test_characters_the_database_refuses_are_removed(self):
        self.assertEqual(hardware._call(lambda: ["odd\x00name", 7]), ["odd name", "7"])


class _Connection:
    """Stands in for the database connection of publisher.py."""

    def __init__(self, broken=False):
        self.broken, self.sent = broken, []

    def execute(self, sql, params=()):
        if self.broken:
            raise RuntimeError("the table is missing")
        self.sent.append(params)


class Reports(unittest.TestCase):
    """publisher.py: the hardware list is an extra and must not be able to stop the health reports."""

    def setUp(self):
        self.saved = dict(os.environ)
        # monitor.py reads .env when it is first loaded: keep the real database out of the tests
        os.environ["MONITOR_PG_URL"] = "postgresql://example.invalid/db"
        import publisher
        self.publisher = publisher

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)

    def test_the_hardware_list_is_sent_only_when_it_changes(self):
        c = _Connection()
        first = self.publisher.push_hardware(c, None)
        self.assertEqual([g["title"] for g in first["groups"]][:3], ["Cameras", "USB devices", "Serial ports"])
        self.assertEqual(len(c.sent), 1)
        self.assertEqual(self.publisher.push_hardware(c, first), first)
        self.assertEqual(len(c.sent), 1, "an unchanged list was sent again")

    def test_a_fault_in_the_hardware_list_does_not_stop_the_reports(self):
        self.assertIsNone(self.publisher.push_hardware(_Connection(broken=True), None))
        saved = hardware.inventory
        hardware.inventory = lambda: 1 / 0
        try:
            self.assertEqual(self.publisher.push_hardware(_Connection(), "the list before"), "the list before")
        finally:
            hardware.inventory = saved


@unittest.skipUnless(os.environ.get("MONITOR_TEST_PG_URL"), "set MONITOR_TEST_PG_URL to a throwaway Postgres")
class EndToEnd(unittest.TestCase):
    """Pi side and dashboard side in one process, meeting in the test database."""

    def test_the_camera_runs_only_while_a_page_is_watching(self):
        import psycopg

        url = os.environ["MONITOR_TEST_PG_URL"]
        os.environ["MONITOR_PG_URL"] = url
        os.environ["MONITOR_CAMERA_CMD"] = "%s -c %s" % (camera.shlex.quote(sys.executable), camera.shlex.quote(WRITER))
        with psycopg.connect(url, autocommit=True) as c:
            c.execute("DROP TABLE IF EXISTS monitor_camera, monitor_camera_viewers")
            c.execute(camera.SCHEMA)

            def row():
                return c.execute("SELECT state, frame IS NOT NULL FROM monitor_camera").fetchone()

            camera.start_publisher()
            self.assertEqual(wait_for(row, 15), ("idle", False))
            time.sleep(camera.VIEWER_POLL + 1)
            self.assertEqual(row(), ("idle", False), "the camera started although nobody was watching")

            hub = camera.Hub()
            end = time.monotonic() + 40
            while time.monotonic() < end and hub.status()["state"] != "live":
                hub.touch()
                time.sleep(0.1)
            status = hub.status()
            self.assertEqual(status["state"], "live", status)
            self.assertEqual((status["width"], status["height"]), (32, 16))
            self.assertEqual(hub.picture[1], JPEG)
            self.assertEqual(row(), ("live", True))
            first = hub.picture[0]
            end = time.monotonic() + 5
            while time.monotonic() < end:
                hub.touch()
                time.sleep(0.1)
            self.assertNotEqual(hub.picture[0], first, "no new picture arrived in 5 seconds")
            self.assertGreater(hub.status()["fps"], 0.5)

            # the page closes: the dashboard stops asking, and the Pi stops the camera and removes the picture
            self.assertEqual(wait_for(lambda: hub.status()["state"] == "off" and row() == ("idle", False) and row(),
                                      camera.LINGER + camera.VIEWER_POLL + camera.GRACE + 10), ("idle", False))
            self.assertEqual(c.execute("SELECT count(*) FROM monitor_camera_viewers").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

import winput  # noqa: E402


class GamePadTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.pad = winput.GamePad(press=self._press)

    def _press(self, name, down):
        if name == "nope":
            return False
        self.events.append((name, down))
        return True

    def test_press_and_release(self):
        self.assertTrue(self.pad.set("W", True))
        self.assertTrue(self.pad.set("w", False))
        self.assertEqual(self.events, [("w", True), ("w", False)])
        self.assertEqual(self.pad.held, set())

    def test_repeat_press_and_stray_release_are_ignored(self):
        self.pad.set("space", True)
        self.pad.set("space", True)
        self.pad.set("e", False)
        self.assertEqual(self.events, [("space", True)])

    def test_unknown_key_is_not_held(self):
        self.assertFalse(self.pad.set("nope", True))
        self.assertEqual(self.pad.held, set())

    def test_release_all_lets_go_of_everything(self):
        for key in ("w", "a", "lmb"):
            self.pad.set(key, True)
        self.events.clear()
        self.pad.release_all()
        self.assertEqual(sorted(self.events),
                         [("a", False), ("lmb", False), ("w", False)])
        self.assertEqual(self.pad.held, set())

    def test_wheel_steps_are_not_held(self):
        self.pad.set("wheelup", True)
        self.assertEqual(self.pad.held, set())

    def test_hold_limit(self):
        for i in range(winput.GamePad.MAX_HELD + 5):
            self.pad.set("k%d" % i, True)
        self.assertEqual(len(self.pad.held), winput.GamePad.MAX_HELD)

    def test_real_keys_map_to_scan_codes(self):
        self.assertEqual(winput.user32.MapVirtualKeyW(ord("W"), 0), 0x11)
        self.assertIsNotNone(winput._vk_of("space"))


if __name__ == "__main__":
    unittest.main()


import xpad  # noqa: E402


class XboxPadTest(unittest.TestCase):
    def test_ioctl_codes_match_the_driver(self):
        self.assertEqual(xpad.IOCTL_PLUGIN_TARGET, 0x2AA004)
        self.assertEqual(xpad.IOCTL_UNPLUG_TARGET, 0x2AA008)
        self.assertEqual(xpad.IOCTL_CHECK_VERSION, 0x2AA00C)
        self.assertEqual(xpad.IOCTL_WAIT_DEVICE_READY, 0x2AA010)
        self.assertEqual(xpad.IOCTL_XUSB_SUBMIT_REPORT, 0x2AA808)

    def test_report_layout(self):
        r = xpad.pack_report(0x1000, 0, 255, 32767, -32768, 0, 1)
        self.assertEqual(len(r), 12)
        self.assertEqual(r, bytes([0x00, 0x10, 0, 255, 0xFF, 0x7F, 0x00, 0x80,
                                   0, 0, 1, 0]))

    def test_report_clamps_out_of_range_values(self):
        self.assertEqual(xpad.pack_report(0, 999, -5, 99999, -99999, 0, 0),
                         xpad.pack_report(0, 255, 0, 32767, -32768, 0, 0))

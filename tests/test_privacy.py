import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

import gui  # noqa: E402

M = gui.HIDDEN_ADDRESS


class MaskTest(unittest.TestCase):
    """Addresses must never reach the screen while hidden, in any form."""

    def test_ipv4(self):
        self.assertEqual(gui.mask_addresses("Listening on https://1.2.3.4:8787/"),
                         "Listening on https://%s:8787/" % M)
        self.assertEqual(gui.mask_addresses("from 5.6.7.8 and 9.9.9.9"),
                         "from %s and %s" % (M, M))

    def test_ipv6(self):
        self.assertEqual(gui.mask_addresses("fe80::1c2b:3ff:fe4a:5b6c"), M)
        self.assertEqual(gui.mask_addresses("https://[fe80::1]:8787/"),
                         "https://[%s]:8787/" % M)
        self.assertEqual(gui.mask_addresses("::ffff:1.2.3.4 locked out"),
                         M + " locked out")

    def test_mask_hides_length(self):
        self.assertEqual(gui.mask_addresses("1.2.3.4"),
                         gui.mask_addresses("100.200.100.200"))

    def test_leaves_other_text(self):
        for text in ("Listening on port 8787 (TLS)", "Version 1.1.3 is available",
                     "locked out for 30s", "at 12:30"):
            self.assertEqual(gui.mask_addresses(text), text)


if __name__ == "__main__":
    unittest.main()

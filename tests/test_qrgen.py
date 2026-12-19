import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

import qrgen  # noqa: E402


def finder_at(m, x0, y0):
    """The 7x7 finder pattern: dark ring, light ring, dark 3x3 centre."""
    for dy in range(7):
        for dx in range(7):
            ring = max(abs(dx - 3), abs(dy - 3))
            if m[y0 + dy][x0 + dx] != (ring != 2):
                return False
    return True


class QrTest(unittest.TestCase):
    def test_size_grows_with_length(self):
        # Version v is 4v+17 modules square; level M byte capacities.
        for text, size in (("a", 21), ("x" * 14, 21), ("x" * 15, 25),
                           ("https://192.0.2.1:8787", 25), ("x" * 213, 57)):
            m = qrgen.encode(text)
            self.assertEqual(len(m), size, text)
            self.assertTrue(all(len(row) == size for row in m))

    def test_too_long(self):
        with self.assertRaises(ValueError):
            qrgen.encode("x" * 214)

    def test_function_patterns(self):
        m = qrgen.encode("https://192.0.2.1:8787")
        n = len(m)
        self.assertTrue(finder_at(m, 0, 0))
        self.assertTrue(finder_at(m, n - 7, 0))
        self.assertTrue(finder_at(m, 0, n - 7))
        self.assertTrue(m[n - 8][8])                    # always-dark module
        for i in range(8, n - 8):                       # timing patterns
            self.assertEqual(m[6][i], i % 2 == 0)
            self.assertEqual(m[i][6], i % 2 == 0)

    def test_deterministic(self):
        self.assertEqual(qrgen.encode("same"), qrgen.encode("same"))


if __name__ == "__main__":
    unittest.main()

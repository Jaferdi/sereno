"""Network traffic for the panel, read from Windows' own interface table."""
import ctypes
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.windows import monitor  # noqa: E402

HARDWARE, FILTER = 1, 2


class NetBytesTest(unittest.TestCase):
    def read(self, *rows):
        """net_bytes() with these (flags, bytes in, bytes out) as Windows' table, and how many times it was freed."""
        size = ctypes.sizeof(monitor.MIB_IF_ROW2)
        table = ctypes.create_string_buffer(8 + size * len(rows))
        ctypes.c_ulong.from_buffer(table).value = len(rows)
        for i, (flags, received, sent) in enumerate(rows):
            row = monitor.MIB_IF_ROW2.from_buffer(table, 8 + size * i)
            row.Flags, row.InOctets, row.OutOctets = flags, received, sent
        freed = []

        def get(out):
            out._obj.value = ctypes.addressof(table)
            return 0

        with mock.patch.object(monitor.win32, "iphlpapi", SimpleNamespace(GetIfTable2=get, FreeMibTable=freed.append)):
            return monitor.net_bytes(), len(freed)

    def test_each_card_counts_once(self):
        # "netstat -e" added up the card and the three filter layers on top of it: 4 times the real traffic.
        self.assertEqual(self.read((HARDWARE, 700, 50), (FILTER, 700, 50), (FILTER, 700, 50), (FILTER, 700, 50),
                                   (0, 0, 9), (HARDWARE, 5 * 2 ** 32, 1)), ((5 * 2 ** 32 + 700, 51), 1))

    def test_the_layout_is_windows_own(self):
        self.assertEqual(ctypes.sizeof(monitor.MIB_IF_ROW2), 1352)

    def test_no_program_is_launched_to_read_it(self):
        # It is read every second, all day long.
        with mock.patch("subprocess.Popen", side_effect=OSError("no")):
            received, sent = monitor.net_bytes()
        self.assertGreaterEqual(min(received, sent), 0)


if __name__ == "__main__":
    unittest.main()

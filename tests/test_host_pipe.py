"""The Windows parent watchdog must never hold a CRT read on descriptor zero."""
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import server


class HostPipeTests(unittest.TestCase):
    def test_windows_watchdog_exits_on_disconnect_without_reading_stdin(self):
        stream = Mock()
        stream.fileno.return_value = 0
        stream.buffer.read.side_effect = AssertionError("Blocking read during native imports")
        runtime = SimpleNamespace(get_osfhandle=Mock(return_value=75))
        windows = SimpleNamespace(PeekNamedPipe=Mock(side_effect=[(0, 0), (0, 0), BrokenPipeError()]))
        with (patch.dict(sys.modules, {"msvcrt": runtime, "_winapi": windows}),
              patch.object(server, "sys", SimpleNamespace(platform="win32", stdin=stream)),
              patch.object(server, "time", SimpleNamespace(sleep=Mock()))):
            server.wait_for_host_exit()
            self.assertEqual(server.time.sleep.call_count, 2)
        runtime.get_osfhandle.assert_called_once_with(0)
        windows.PeekNamedPipe.assert_called_with(75)
        stream.buffer.read.assert_not_called()

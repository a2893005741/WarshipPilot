"""MuMu 12 IPC takes display pixels, not Android raw touch axes."""
import unittest
from unittest.mock import Mock, call, patch

from module.device.connection import DeviceConfig
from module.device.device import Device, ScreenSizeError
from module.device.method.nemu_ipc import NemuIpcImpl
from module.ui import assets
from tests import test_expedition as expedition
from tests.test_native import PagedEmulator


# Relevant lines from dumpsys input on the affected MuMu 12 instance.
PORTRAIT = '''    Touch Input Mapper (mode - DIRECT):
      Raw Touch Axes:
        X: min=0, max=720, flat=0, fuzz=0, resolution=0
        Y: min=0, max=1280, flat=0, fuzz=0, resolution=0
      Viewport INTERNAL: displayId=0, orientation=1, logicalFrame=[0, 0, 1280, 720]
      RawSurfaceWidth: 720px
      RawSurfaceHeight: 1280px
      SurfaceOrientation: 1
      Bounded display id: 0
'''


class NemuTouchTest(unittest.TestCase):
    def setUp(self):
        # Connection.__init__ sets adbutils.adb_path globally, even offline.
        with patch('module.device.connection.adbutils.adb_path'):
            self.device = Device(DeviceConfig(Emulator_ControlMethod='nemu_ipc'), connect=False)
        self.device.nemu_ipc = self.ipc = Mock(version='12.0', display_id=0)
        self.device.sleep = Mock()
        self.device.adb_shell = Mock(return_value=PORTRAIT)

    def test_survey_from_home_without_badge(self):
        game = PagedEmulator()
        self.device.screenshot = game.screenshot
        self.ipc.down.side_effect = game.click
        result = expedition.task(self.device, survey=True).run()
        self.assertEqual(result.pages, ['港区', '出征-远征', '港区'])
        self.assertEqual(result.remaining, [])
        self.assertEqual(game.clicks.count(game.SORTIE), 1)

    def test_expedition_through_portrait_touch_panel(self):
        game = expedition.FlowTest.game()
        self.device.screenshot = game.screenshot
        self.ipc.down.side_effect = game.click
        result = expedition.task(self.device).run()
        self.assertEqual(self.ipc.down.call_args_list[0], call(1200, 699))
        self.assertEqual((result.collected, result.redeployed, game.state), (2, 2, 'home'))
        self.assertEqual(self.ipc.up.call_count, result.inputs)

    def test_long_press_uses_display_pixels_despite_raw_panel_orientation(self):
        self.device.long_click_nemu_ipc(*assets.SORTIE.screen())
        self.ipc.down.assert_called_once_with(1200, 699)
        self.device.adb_shell.assert_not_called()

    def test_swipe_keeps_logical_coordinates_for_all_samples(self):
        points = [(0, 0), (640, 360), (1279, 719)]
        with patch('module.device.method.nemu_ipc.insert_swipe', return_value=points):
            self.device.swipe(points[0], points[-1])
        self.assertEqual(self.ipc.down.call_args_list, [call(*point) for point in points])
        self.ipc.up.assert_called_once_with()

    def test_drag_keeps_display_coordinates_during_hold(self):
        points = [(123, 45), (1200, 699)]
        with patch('module.device.method.nemu_ipc.insert_swipe', return_value=points):
            self.device.drag_nemu_ipc(*points, point_random=(0, 0, 0, 0), hold_duration=0.4)
        self.assertEqual(self.ipc.down.call_args_list, [call(123, 45)] + [call(1200, 699)] * 4)
        self.ipc.up.assert_called_once_with()

    def test_portrait_startup_then_landscape_refreshes_handle_before_input(self):
        # The instance initially returned two portrait frames before the game opened.
        ipc = self.device.nemu_ipc = NemuIpcImpl.__new__(NemuIpcImpl)
        ipc.width = ipc.height = 0
        ipc.version, ipc.display_id, ipc.connect_id = '12.0', 0, 11
        ipc.nemu_folder, ipc.instance_id = 'MuMu', 1
        ipc.lib = Mock()
        for name in ('nemu_connect', 'nemu_disconnect', 'nemu_capture_display',
                     'nemu_input_event_touch_down', 'nemu_input_event_touch_up'):
            getattr(ipc.lib, name).__name__ = name
        ipc.lib.nemu_connect.return_value = 12
        ipc.lib.nemu_disconnect.return_value = None
        ipc.lib.nemu_input_event_touch_down.return_value = 0
        ipc.lib.nemu_input_event_touch_up.return_value = 0
        size = (720, 1280)

        def capture(handle, display, length, width, height, pixels):
            width.contents.value, height.contents.value = size
            if length:
                pixels.contents[0] = handle
            return 0

        ipc.lib.nemu_capture_display.side_effect = capture
        self.device.get_orientation = Mock(return_value=0)
        self.device._screenshot_interval = Mock()
        for _ in range(2):
            with self.assertRaises(ScreenSizeError):
                self.device.screenshot()
        ipc.lib.nemu_disconnect.assert_not_called()
        size = (1280, 720)
        for _ in range(2):
            self.assertEqual(self.device.screenshot()[-1, 0, 0], 12)
        self.device.click(*assets.SORTIE.screen())
        ipc.lib.nemu_disconnect.assert_called_once_with(11)
        ipc.lib.nemu_connect.assert_called_once_with('MuMu', 1)
        ipc.lib.nemu_input_event_touch_down.assert_called_once_with(12, 0, 1200, 699)
        ipc.lib.nemu_input_event_touch_up.assert_called_once_with(12, 0)

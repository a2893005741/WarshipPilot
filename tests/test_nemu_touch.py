"""Replay MuMu 12's portrait touch surface under the landscape game, without a device."""
import unittest
from unittest.mock import Mock, call, patch

from module.device.connection import DeviceConfig
from module.device.device import Device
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
        self.ipc.down.side_effect = lambda x, y: game.click(y, 720 - x)
        result = expedition.task(self.device, survey=True).run()
        self.assertEqual(result.pages, ['港区', '出征-远征', '港区'])
        self.assertEqual(result.remaining, [])
        self.assertEqual(game.clicks.count(game.SORTIE), 1)

    def test_expedition_through_portrait_touch_panel(self):
        game = expedition.FlowTest.game()
        self.device.screenshot = game.screenshot
        self.ipc.down.side_effect = lambda x, y: game.click(y, 720 - x)
        result = expedition.task(self.device).run()
        self.assertEqual(self.ipc.down.call_args_list[0], call(21, 1200))
        self.assertEqual((result.collected, result.redeployed, game.state), (2, 2, 'home'))
        self.assertEqual(self.ipc.up.call_count, result.inputs)

    def test_reverse_orientation_is_read_before_the_next_gesture(self):
        self.device.click(640, 360)
        self.device.adb_shell.return_value = PORTRAIT.replace('orientation=1', 'orientation=3').replace(
            'SurfaceOrientation: 1', 'SurfaceOrientation: 3')
        self.device.long_click_nemu_ipc(*assets.SORTIE.screen())
        self.assertEqual(self.ipc.down.call_args_list, [call(360, 640), call(699, 80)])

    def test_landscape_or_other_display_is_not_rotated(self):
        landscape = PORTRAIT.replace('Width: 720px', 'Width: 1280px').replace('Height: 1280px', 'Height: 720px')
        for layout in (landscape, PORTRAIT.replace('displayId=0', 'displayId=2'),
                       PORTRAIT.replace('DIRECT', 'POINTER'), '', PORTRAIT.replace('1280, 720]', '720, 1280]')):
            with self.subTest(layout=layout):
                self.device.adb_shell.return_value = layout
                self.device.click(*assets.SORTIE.screen())
                self.ipc.down.assert_called_with(1200, 699)

    def test_other_sdk_keeps_screen_coordinates(self):
        self.ipc.version = '15.0'
        self.device.click(*assets.SORTIE.screen())
        self.ipc.down.assert_called_once_with(1200, 699)
        self.device.adb_shell.assert_not_called()

    def test_swipe_uses_one_orientation_for_all_samples(self):
        points = [(0, 0), (640, 360), (1279, 719)]
        with patch('module.device.method.nemu_ipc.insert_swipe', return_value=points):
            self.device.swipe(points[0], points[-1])
        self.assertEqual(self.ipc.down.call_args_list, [call(720, 0), call(360, 640), call(1, 1279)])
        self.device.adb_shell.assert_called_once_with(['dumpsys', 'input'])
        self.ipc.up.assert_called_once_with()

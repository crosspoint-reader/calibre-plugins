import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


# Load the driver without Calibre or a reader.
plugin = ModuleType('test_drive_names_driver')
plugin.__path__ = [str(Path(__file__).resolve().parents[1] / 'crosspoint_reader')]
plugin.ws_client = None
prefs = {}
with patch.dict(sys.modules, {
    plugin.__name__: plugin,
    'test_drive_names_driver.config': SimpleNamespace(CrossPointConfigWidget=None, PREFS=prefs),
    'test_drive_names_driver.log': SimpleNamespace(add_log=None),
    'calibre.devices.errors': SimpleNamespace(ControlError=Exception),
    'calibre.devices.interface': SimpleNamespace(DevicePlugin=object),
    'calibre.devices.usbms.deviceconfig': SimpleNamespace(DeviceConfig=type('DeviceConfig', (), {})),
    'calibre.devices.usbms.books': SimpleNamespace(Book=None, BookList=None),
    'calibre.ebooks.metadata.book.base': SimpleNamespace(Metadata=None),
}):
    from test_drive_names_driver.driver import CrossPointDevice


class DriveNameTest(unittest.TestCase):
    def setUp(self):
        prefs.clear()
        prefs.update(host='10.0.0.2', debug=False)
        self.device = CrossPointDevice.__new__(CrossPointDevice)
        self.device._log = Mock()
        self.device.device_host = None
        self.device.device_model = None

    def connect(self, host, status):
        self.device.device_host = host
        self.device._http_get_json = Mock(side_effect=[status])
        self.device._detect_device_model()
        return self.device.get_device_information()[-1]['main']

    def test_name_follows_the_reader_but_storage_uuid_stays_host_based(self):
        self.connect('10.0.0.2', {'device': 'X4', 'deviceId': 'a' * 64})
        self.device.set_driveinfo_name('main', 'Desk')
        drive = self.connect('10.0.0.3', {'device': 'X4', 'deviceId': 'a' * 64})
        self.assertEqual(drive['device_name'], 'Desk')
        self.assertEqual(drive['device_store_uuid'], 'crosspoint-10-0-0-3')
        self.assertEqual(drive['location_code'], 'main')
        self.device._http_get_json.assert_called_once_with(
            '/api/status', params={'plugin': 'calibre'}, timeout=4)
        other = self.connect('10.0.0.2', {'device': 'X4', 'deviceId': 'b' * 64})
        self.assertEqual(other['device_name'], self.device.gui_name)
        self.assertNotIn('a' * 64, str(self.device._log.call_args_list))

    def test_no_automatic_transfer_of_a_host_name_to_a_different_reader(self):
        self.connect('10.0.0.2', {'device': 'X3'})
        self.device.set_driveinfo_name('main', 'Legacy')
        drive = self.connect('10.0.0.2', {'device': 'X3', 'deviceId': 'a' * 64})
        self.assertEqual(drive['device_name'], self.device.gui_name)
        self.device.set_driveinfo_name('main', 'New')
        self.device.set_driveinfo_name('main', '')
        self.assertEqual(self.device.get_device_information()[-1]['main']['device_name'],
                         self.device.gui_name)
        self.assertEqual(self.connect(None, {'device': 'X3'})['device_name'], 'Legacy')

    def test_missing_invalid_or_failed_status_cannot_reuse_a_previous_identity(self):
        for status in [{}, {'deviceId': 1}, {'deviceId': 'a' * 63},
                       {'deviceId': 'z' * 64}, OSError('offline')]:
            with self.subTest(status=status):
                self.connect('10.0.0.2', {'device': 'X4', 'deviceId': 'a' * 64})
                self.device.set_driveinfo_name('main', 'Desk')
                drive = self.connect('10.0.0.3', status)
                self.assertEqual(drive['device_name'], self.device.gui_name)
                self.assertIsNone(self.device.device_model)

    def test_disconnect_clears_the_current_reader(self):
        for disconnect in (self.device.eject, self.device.stop_plugin):
            with self.subTest(disconnect=disconnect.__name__):
                self.connect('10.0.0.2', {'deviceId': 'a' * 64})
                self.device.set_driveinfo_name('main', 'Desk')
                disconnect()
                self.assertEqual(self.device.get_device_information()[-1]['main']['device_name'],
                                 self.device.gui_name)

import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


class ControlError(Exception):
    def __init__(self, desc):
        super().__init__(desc)


# Load the actual driver without Calibre or a connected reader.
plugin = ModuleType('test_backloading_driver')
plugin.__path__ = [str(Path(__file__).resolve().parents[1] / 'crosspoint_reader')]
plugin.ws_client = None
with patch.dict(sys.modules, {
    plugin.__name__: plugin,
    'test_backloading_driver.config': SimpleNamespace(CrossPointConfigWidget=None, PREFS={}),
    'test_backloading_driver.log': SimpleNamespace(add_log=None),
    'calibre.devices.errors': SimpleNamespace(ControlError=ControlError),
    'calibre.devices.interface': SimpleNamespace(DevicePlugin=object),
    'calibre.devices.usbms.deviceconfig': SimpleNamespace(DeviceConfig=type('DeviceConfig', (), {})),
    'calibre.devices.usbms.books': SimpleNamespace(Book=None, BookList=None),
    'calibre.ebooks.metadata.book.base': SimpleNamespace(Metadata=None),
}):
    from test_backloading_driver.driver import CrossPointDevice


def response(data, length=None):
    stream = io.BytesIO(data)
    stream.headers = {} if length is None else {'Content-Length': str(length)}
    return stream


class BackloadingTest(unittest.TestCase):
    def setUp(self):
        self.device = CrossPointDevice.__new__(CrossPointDevice)
        self.device._http_base = lambda: 'http://reader.invalid'
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.files = []

        def download(path, outfile):
            self.files.append(outfile)
            return CrossPointDevice.get_file(self.device, path, outfile)

        self.device.get_file = download
        self.ptempfile = SimpleNamespace(
            PersistentTemporaryDirectory=lambda: tempfile.mkdtemp(dir=directory.name))
        modules = patch.dict(sys.modules, {
            'calibre': SimpleNamespace(sanitize_file_name=lambda name: name.replace(':', '_')),
            'calibre.ptempfile': self.ptempfile,
            'calibre.utils.filenames': SimpleNamespace(shorten_components_to=lambda limit, names: names),
        })
        modules.start()
        self.addCleanup(modules.stop)

    def test_downloads_are_closed_and_readable_after_a_partial_failure(self):
        self.assertIsNone(self.device.BACKLOADING_ERROR_MESSAGE)
        paths = [r'\作者\雪 + 1&2.epub', r'\Books\Bad.xtc', '/Books/Last.xtch']
        data = b'a' * 70000
        replies = [response(data, len(data)), response(b'bad', 10), response(b'last')]
        with patch('urllib.request.urlopen', side_effect=replies) as get:
            first, error, last = self.device.prepare_addable_books(paths)

        urls = [urlsplit(call.args[0]) for call in get.call_args_list]
        self.assertEqual([url.path for url in urls], ['/download'] * 3)
        self.assertEqual([parse_qs(url.query)['path'][0] for url in urls],
                         ['/作者/雪 + 1&2.epub', '/Books/Bad.xtc', '/Books/Last.xtch'])
        self.assertTrue(all(f.closed for f in self.files + replies))
        self.assertEqual(Path(first).suffix, '.epub')
        self.assertEqual(Path(first).read_bytes(), data)
        self.assertEqual(error[0], paths[1])
        self.assertIsInstance(error[1], ControlError)
        self.assertIn('Expected 10 bytes, received 3', error[2])
        self.assertFalse(Path(self.files[1].name).exists())
        self.assertEqual(Path(last).suffix, '.xtch')
        self.assertEqual(Path(last).read_bytes(), b'last')

    def test_preserves_names_for_metadata_fallback_without_overwriting_duplicates(self):
        # Calibre infers the title and author from the basename if there is no
        # metadata reader for the format or embedded metadata is disabled.
        name = 'Winter Sun - Ana May.epub'
        paths = ['One/' + name, 'Two/' + name, r'\Books\花与雪.xtc']
        replies = [response(b'first'), response(b'second'), response(b'third')]
        with patch('urllib.request.urlopen', side_effect=replies):
            files = [Path(p) for p in self.device.prepare_addable_books(paths)]
        self.assertEqual([p.name for p in files], [name, name, '花与雪.xtc'])
        self.assertEqual([p.read_bytes() for p in files], [b'first', b'second', b'third'])

    def test_sanitizes_only_the_local_basename(self):
        remote = '/A/Notes: Spring.xtch'
        with patch('urllib.request.urlopen', return_value=response(b'data')) as get:
            local, = self.device.prepare_addable_books([remote])
        self.assertEqual(Path(local).name, 'Notes_ Spring.xtch')
        self.assertEqual(parse_qs(urlsplit(get.call_args.args[0]).query)['path'], [remote])

    def test_failed_cleanup_keeps_the_download_error_and_continues(self):
        with patch('urllib.request.urlopen', side_effect=[OSError('offline'), response(b'ok')]), \
                patch('os.remove', side_effect=PermissionError('busy')) as remove:
            error, good = self.device.prepare_addable_books(['/bad.epub', '/good.epub'])
        remove.assert_called_once_with(self.files[0].name)
        self.assertIsInstance(error[1], ControlError)
        self.assertIn('offline', error[2])
        self.assertNotIn('busy', error[2])
        self.assertEqual(Path(good).read_bytes(), b'ok')

    def test_tempfile_creation_failure_cannot_remove_the_previous_download(self):
        create = self.ptempfile.PersistentTemporaryDirectory
        with patch.object(self.ptempfile, 'PersistentTemporaryDirectory',
                          side_effect=[create(), OSError('full')]), \
                patch('urllib.request.urlopen', return_value=response(b'keep')):
            first, error = self.device.prepare_addable_books(['/first.epub', '/second.epub'])
        self.assertEqual(error[0], '/second.epub')
        self.assertIsInstance(error[1], OSError)
        self.assertEqual(Path(first).read_bytes(), b'keep')

import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch


# Load the actual driver without Calibre or a connected reader.
plugin = ModuleType('test_library_driver')
plugin.__path__ = [str(Path(__file__).resolve().parents[1] / 'crosspoint_reader')]
plugin.ws_client = None
with patch.dict(sys.modules, {
    plugin.__name__: plugin,
    'test_library_driver.config': SimpleNamespace(CrossPointConfigWidget=None, PREFS={}),
    'test_library_driver.log': SimpleNamespace(add_log=None),
    'calibre.devices.errors': SimpleNamespace(ControlError=Exception),
    'calibre.devices.interface': SimpleNamespace(DevicePlugin=object),
    'calibre.devices.usbms.deviceconfig': SimpleNamespace(DeviceConfig=type('DeviceConfig', (), {})),
    'calibre.devices.usbms.books': SimpleNamespace(Book=None, BookList=None),
    'calibre.ebooks.metadata.book.base': SimpleNamespace(
        Metadata=lambda title, authors: SimpleNamespace(title=title, authors=authors)),
}):
    from test_library_driver.driver import CrossPointDevice


def book(title, author_sort='Dinniman, Matt', series=None, index=None):
    author = ' '.join(reversed(author_sort.split(', ')))
    return dict(title=title, author_sort=author_sort, authors=[author],
                series=series, series_index=index)


class LibraryMatchTest(unittest.TestCase):
    def match(self, path, *books):
        driver = CrossPointDevice.__new__(CrossPointDevice)
        api = SimpleNamespace(field_for=lambda field, bid: books[bid][field])
        with patch.dict(sys.modules, {
            'calibre.utils.filenames': SimpleNamespace(ascii_filename=lambda s: s.replace(':', '_')),
            'calibre.ebooks.metadata': SimpleNamespace(fmt_sidx=lambda n: f'{n:g}'),
        }):
            index = {}
            for bid, record in enumerate(books):
                record['uuid'] = f'book-{bid}'
                index.setdefault(driver._norm_title(record['title']), []).append(bid)
            return driver._match_from_library((api, index), path)

    def test_series_template_with_and_without_a_series(self):
        for title, prefix, series, number in [
            ('This Inevitable Ruin', 'DCC - 7', 'DCC', 7.0),
            ('Operation Bounce House', '-', None, None),
        ]:
            with self.subTest(title=title):
                match = self.match(f'/Dinniman, Matt/{prefix} - {title}.epub',
                                   book(title, series=series, index=number))
                self.assertIsNotNone(match)
                self.assertEqual((match.title, match.authors, match.uuid),
                                 (title, ['Matt Dinniman'], 'book-0'))

    def test_full_title_and_title_before_author_still_take_precedence(self):
        path = '/Dinniman, Matt/DCC - 7 - One.epub'
        tail = book('One', series='DCC', index=7)
        self.assertEqual(self.match(path, tail, book('DCC - 7 - One')).uuid, 'book-1')
        self.assertEqual(self.match(path, tail, book('DCC - 7')).uuid, 'book-1')

    def test_do_not_treat_an_author_as_the_title(self):
        path = '/Dinniman, Matt/Other Book - Matt Dinniman.epub'
        self.assertIsNone(self.match(path, book('Matt Dinniman')))

    def test_require_the_author_folder_series_and_index(self):
        candidate = book('One', 'Li', 'Vol', 7)
        for path in ['/Alice/Vol - 7 - One.epub', '/Li/Other/Vol - 7 - One.epub',
                     '/Li/Vol - 1 - One.epub', '/Li/Other - 7 - One.epub',
                     '/Vol - 7 - One.epub', '/Li/- - One.epub']:
            with self.subTest(path=path):
                self.assertIsNone(self.match(path, candidate))

    def test_disambiguate_only_if_a_single_template_matches(self):
        path = '/Dinniman, Matt/DCC - 7 - One.epub'
        first = book('One', series='DCC', index=1)
        second = book('One', series='DCC', index=7)
        self.assertEqual(self.match(path, first, second).uuid, 'book-1')
        self.assertIsNone(self.match(path, second, second.copy()))

    def test_normalize_punctuation_and_keep_separators_in_titles(self):
        path = '/Smith, J. K./Vol. 1 - 2.5 - Foo_ One - Two.epub'
        candidate = book('Foo: One - Two', 'Smith, J. K.', 'Vol. 1', 2.5)
        self.assertEqual(self.match(path, candidate).title, 'Foo: One - Two')
        self.assertIsNone(self.match(path.replace('Foo_', 'Foo.'), candidate))

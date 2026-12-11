from pathlib import Path
import unittest
try:
    import PIL
except ModuleNotFoundError:
    PIL=None
else:
    import device_gallery


@unittest.skipIf(PIL is None,'Pillow is not installed (device_gallery requires it)')
class GalleryTests(unittest.TestCase):
    def test_s1_max_matches_adb_name(self):
        root=Path(__file__).parent/'device-gallery'
        self.assertEqual(device_gallery.find('soullink_S1max',root).name,'soullink-s1-max.png')

    def test_s1_is_not_confused_with_max(self):
        root=Path(__file__).parent/'device-gallery'
        self.assertNotEqual(device_gallery.find('Soullink S1',root),device_gallery.find('Soullink S1 Max',root))

    def test_unknown_model_does_not_get_another_photo(self):
        self.assertIsNone(device_gallery.find('Unknown box',Path(__file__).parent/'device-gallery'))

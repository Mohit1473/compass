import tempfile
import unittest
from pathlib import Path
from unittest import mock

from compass import setkey


class SetKeyTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / ".env"

    def tearDown(self):
        self.dir.cleanup()

    def test_creates_file(self):
        setkey.save("TRANSPORT_VIC_API_KEY", "abc", self.path)
        self.assertEqual(self.path.read_text(), "TRANSPORT_VIC_API_KEY=abc\n")

    def test_replaces_only_that_line(self):
        self.path.write_text("# note\nTRANSPORT_VIC_API_KEY=\nGEMINI_API_KEY=g1\n")
        setkey.save("TRANSPORT_VIC_API_KEY", "new", self.path)
        self.assertEqual(self.path.read_text(),
                         "# note\nTRANSPORT_VIC_API_KEY=new\nGEMINI_API_KEY=g1\n")

    def test_clean_removes_hidden_control_characters(self):
        self.assertEqual(setkey.clean("ab\x1acd\x16-12\r\n"), "abcd-12")

    def test_reads_clipboard_first(self):
        with mock.patch.object(setkey, "ROOT", Path(self.dir.name)), \
             mock.patch.object(setkey, "from_clipboard", return_value=" CLIP-KEY\x1a\n"), \
             mock.patch("getpass.getpass") as prompt, \
             mock.patch("builtins.print") as printed:
            self.assertEqual(setkey.main([]), 0)
        prompt.assert_not_called()
        self.assertIn("TRANSPORT_VIC_API_KEY=CLIP-KEY\n", self.path.read_text())
        said = " ".join(str(a) for c in printed.call_args_list for a in c.args)
        self.assertNotIn("CLIP-KEY", said)

    def test_clean_strips_quotes_and_spaces(self):
        self.assertEqual(setkey.clean('  "abc123"  '), "abc123")

    def test_main_never_prints_key(self):
        with mock.patch.object(setkey, "ROOT", Path(self.dir.name)), \
             mock.patch.object(setkey, "from_clipboard", return_value=None), \
             mock.patch("getpass.getpass", return_value="SECRET123"), \
             mock.patch("builtins.print") as printed:
            self.assertEqual(setkey.main([]), 0)
        said = " ".join(str(a) for c in printed.call_args_list for a in c.args)
        self.assertNotIn("SECRET123", said)
        self.assertIn("TRANSPORT_VIC_API_KEY=SECRET123", self.path.read_text())

    def test_pick_key_ignores_label(self):
        key = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
        self.assertEqual(setkey.pick_key(f"API Key: {key} Copy")[0], key)
        self.assertEqual(setkey.pick_key(key), (key, ""))

    def test_pick_key_accepts_dots_and_equals(self):
        key = "abc.DEF_123+xyz/987=="
        self.assertEqual(setkey.pick_key(f"Token {key}")[0], key)

    def test_pick_key_skips_addresses_and_project_names(self):
        key = "AIzaSyA1b2C3d4E5f6G7h8I9j0KlMnOpQrStUvW"
        copied = (f"compass projects/123456789012 aistudio.google.com/apikey "
                  f"https://ai.google.dev/docs {key} Copy")
        self.assertEqual(setkey.pick_key(copied)[0], key)
        self.assertIsNone(setkey.pick_key("Name compass Project projects/123456789012")[0])

    def test_shape_hides_text(self):
        text = setkey.shape(["Hello", "secret-123"])
        self.assertNotIn("Hello", text)
        self.assertNotIn("secret", text)
        self.assertIn("2 parts: 5 chars (letters)", text)

    def test_pick_key_refuses_two_keys(self):
        k1, k2 = "a" * 30, "b" * 30
        self.assertIsNone(setkey.pick_key(f"Primary {k1} Secondary {k2}")[0])

    def test_rejects_key_with_space(self):
        with mock.patch.object(setkey, "ROOT", Path(self.dir.name)), \
             mock.patch.object(setkey, "from_clipboard", return_value=None), \
             mock.patch("getpass.getpass", return_value="abc def"), \
             mock.patch("builtins.print"):
            self.assertEqual(setkey.main([]), 1)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()

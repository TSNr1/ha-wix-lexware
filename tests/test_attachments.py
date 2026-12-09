import corepath  # noqa: F401
import unittest
from email.message import EmailMessage

from core.attachments import AttachmentError, MAX_TOTAL_BYTES, attach, check_size, is_plain_name, names_of


class AttachmentsTest(unittest.TestCase):
    def test_names_of(self):
        self.assertEqual(names_of(["AGB.pdf", " AGB.pdf ", "", "W.pdf"]), ("AGB.pdf", "W.pdf"))
        self.assertEqual(names_of("AGB.pdf"), ("AGB.pdf",))
        self.assertEqual(names_of(None), ())

    def test_plain_name(self):
        self.assertTrue(is_plain_name("AGB 2026.pdf"))
        for bad in ("", "..", "../x.pdf", "a/b.pdf", "a\\b.pdf"):
            self.assertFalse(is_plain_name(bad))

    def test_size(self):
        check_size([b"x" * 100])
        with self.assertRaises(AttachmentError):
            check_size([b"x" * MAX_TOTAL_BYTES, b"y"])

    def test_attach(self):
        msg = EmailMessage()
        msg.set_content("Hallo")
        attach(msg, [("AGB.pdf", b"%PDF"), ("Info.unbekannt", b"x")])
        parts = list(msg.iter_attachments())
        self.assertEqual([p.get_filename() for p in parts], ["AGB.pdf", "Info.unbekannt"])
        self.assertEqual(parts[0].get_content_type(), "application/pdf")
        self.assertEqual(parts[1].get_content_type(), "application/octet-stream")


if __name__ == "__main__":
    unittest.main()

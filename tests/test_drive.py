"""Google Drive links: only Drive / Docs addresses are accepted, and the right download link is built. No network."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))
import drive  # noqa: E402
from errors import ApiError  # noqa: E402

FID = "1AbCdEfGhIjKlMnOpQrStUv"


class DriveLinks(unittest.TestCase):
    def test_links_are_turned_into_downloads(self):
        self.assertEqual(drive.file_link(f"https://drive.google.com/file/d/{FID}/view?usp=sharing")[0],
                         f"https://drive.google.com/uc?export=download&id={FID}")
        self.assertEqual(drive.file_link(f"https://drive.google.com/open?id={FID}")[0], f"https://drive.google.com/uc?export=download&id={FID}")
        self.assertEqual(drive.file_link(f"https://docs.google.com/document/d/{FID}/edit"),
                         (f"https://docs.google.com/document/d/{FID}/export?format=docx", "resume.docx"))

    def test_other_addresses_are_refused(self):
        for url in ("http://drive.google.com/file/d/" + FID, "https://evil.example/file/d/" + FID, "https://drive.google.com.evil.example/file/d/" + FID,
                    "https://127.0.0.1/file/d/" + FID, "file:///etc/passwd", "https://drive.google.com/drive/folders/x", ""):
            with self.assertRaises(ApiError, msg=url):
                drive.file_link(url)

    def test_redirects_stay_on_google(self):
        self.assertTrue(drive._allowed("drive.usercontent.google.com"))
        self.assertTrue(drive._allowed("doc-0s-4c-docs.googleusercontent.com"))
        for host in ("evil.example", "googleusercontent.com.evil.example", "169.254.169.254", ""):
            self.assertFalse(drive._allowed(host), host)


if __name__ == "__main__":
    unittest.main()

"""Phase 7.3 TDD unit and API tests for School Branding Settings and secure Logo management."""

from __future__ import annotations

import io
import struct
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.template_schema import DEFAULT_SCHOOL_NAME


def _minimal_valid_png() -> bytes:
    ihdr_data = struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0)
    ihdr_chunk = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"
    idat_chunk = struct.pack(">I", 2) + b"IDAT" + b"\x78\x9c" + b"\x00\x00\x00\x00"
    iend_chunk = struct.pack(">I", 0) + b"IEND" + b"\xae\x42\x60\x82"
    return b"\x89PNG\r\n\x1a\n" + ihdr_chunk + idat_chunk + iend_chunk


def _minimal_valid_webp() -> bytes:
    vp8_payload = b"\x00" * 10
    riff_body = b"WEBP" + b"VP8 " + struct.pack("<I", len(vp8_payload)) + vp8_payload
    return b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body


def _minimal_valid_jpeg() -> bytes:
    # SOI + APP0 + SOF0(16x16) + SOS + EOI
    sof0_body = struct.pack(">BHHB", 8, 16, 16, 1) + b"\x01\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_body) + 2) + sof0_body
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + sof0 + b"\xff\xda\x00\x08\x01\x01\x00\x00?\x00\xff\xd9"


class Phase73BrandingApiTestCase(unittest.TestCase):
    """Verify Alams Schooling Pakistan branding settings, logo upload security, and path hygiene."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.root / "database" / "test_examcraft.db",
                "STORAGE_DIR": self.root / "storage",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_get_and_update_branding_settings_defaults_and_validation(self) -> None:
        get_resp = self.client.get("/api/settings/branding")
        self.assertEqual(get_resp.status_code, 200)
        data = get_resp.get_json()["data"]
        self.assertEqual(data["school_name"], DEFAULT_SCHOOL_NAME)
        self.assertFalse(data["has_logo"])
        self.assertIsNone(data["logo_url"])

        # Reject empty school_name or script tag
        bad_empty = self.client.put("/api/settings/branding", json={"school_name": "   "})
        self.assertEqual(bad_empty.status_code, 400)

        bad_xss = self.client.put(
            "/api/settings/branding",
            json={"school_name": "ALAMS <script>alert(1)</script>"},
        )
        self.assertEqual(bad_xss.status_code, 400)

        upd_resp = self.client.put(
            "/api/settings/branding",
            json={
                "school_name": "ALAMS SCHOOLING PAKISTAN (MAIN CAMPUS)",
                "address": "Gulberg III, Lahore",
                "contact_information": "042-111-000-111",
                "default_academic_session": "2026-2027",
                "default_exam_heading": "First Term Examination",
                "default_footer_text": "Alams Schooling Pakistan — Confidential",
            },
        )
        self.assertEqual(upd_resp.status_code, 200)
        updated = upd_resp.get_json()["data"]
        self.assertEqual(updated["school_name"], "ALAMS SCHOOLING PAKISTAN (MAIN CAMPUS)")
        self.assertEqual(updated["address"], "Gulberg III, Lahore")

    def test_logo_upload_security_rejects_svg_spoofed_and_oversized_files(self) -> None:
        # Reject SVG
        svg_resp = self.client.post(
            "/api/settings/branding/logo",
            data={"logo": (io.BytesIO(b"<svg onload=alert(1)></svg>"), "logo.svg")},
            content_type="multipart/form-data",
        )
        self.assertEqual(svg_resp.status_code, 400)

        # Reject spoofed .png extension with HTML/text payload
        spoof_resp = self.client.post(
            "/api/settings/branding/logo",
            data={"logo": (io.BytesIO(b"<html><script>alert(1)</script></html>"), "fake.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(spoof_resp.status_code, 400)

        # Reject oversized > 2 MB PNG
        huge = _minimal_valid_png() + (b"\x00" * (2 * 1024 * 1024 + 64))
        huge_resp = self.client.post(
            "/api/settings/branding/logo",
            data={"logo": (io.BytesIO(huge), "huge.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(huge_resp.status_code, 400)

    def test_logo_upload_serve_replace_and_delete_without_exposing_paths(self) -> None:
        # Before upload -> 404 on logo GET
        missing_logo = self.client.get("/api/settings/branding/logo")
        self.assertEqual(missing_logo.status_code, 404)

        # Upload PNG with path traversal filename attempt -> safely randomized UUID stored
        png_bytes = _minimal_valid_png()
        up_png = self.client.post(
            "/api/settings/branding/logo",
            data={"logo": (io.BytesIO(png_bytes), "../../evil_name.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(up_png.status_code, 200)
        body_text = up_png.get_data(as_text=True)
        self.assertNotIn(str(self.root), body_text)
        data = up_png.get_json()["data"]
        self.assertTrue(data["has_logo"])
        self.assertEqual(data["logo_url"], "/api/settings/branding/logo")
        self.assertEqual(data["logo_mime_type"], "image/png")

        # Serve PNG
        get_png = self.client.get("/api/settings/branding/logo")
        self.assertEqual(get_png.status_code, 200)
        self.assertEqual(get_png.mimetype, "image/png")
        self.assertEqual(get_png.data, png_bytes)

        # Replace with WEBP & JPEG
        webp_bytes = _minimal_valid_webp()
        up_webp = self.client.post(
            "/api/settings/branding/logo",
            data={"logo": (io.BytesIO(webp_bytes), "crest.webp")},
            content_type="multipart/form-data",
        )
        self.assertEqual(up_webp.status_code, 200)
        self.assertEqual(up_webp.get_json()["data"]["logo_mime_type"], "image/webp")

        jpeg_bytes = _minimal_valid_jpeg()
        up_jpeg = self.client.post(
            "/api/settings/branding/logo",
            data={"logo": (io.BytesIO(jpeg_bytes), "crest.jpg")},
            content_type="multipart/form-data",
        )
        self.assertEqual(up_jpeg.status_code, 200)
        self.assertEqual(up_jpeg.get_json()["data"]["logo_mime_type"], "image/jpeg")

        # Ensure only one file remains in logos dir (old files cleaned up)
        logo_files = list((self.root / "storage" / "branding" / "logos").glob("*"))
        self.assertEqual(len(logo_files), 1)

        # Delete logo -> restores placeholder
        del_resp = self.client.delete("/api/settings/branding/logo")
        self.assertEqual(del_resp.status_code, 200)
        self.assertFalse(del_resp.get_json()["data"]["has_logo"])
        self.assertIsNone(del_resp.get_json()["data"]["logo_url"])
        self.assertEqual(list((self.root / "storage" / "branding" / "logos").glob("*")), [])
        self.assertEqual(self.client.get("/api/settings/branding/logo").status_code, 404)


if __name__ == "__main__":
    unittest.main()

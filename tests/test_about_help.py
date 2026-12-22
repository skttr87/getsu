"""
About text under the Help body: the four VB-CABLE points, the RNNoise credit, the website link (same opener as
Check for updates), and the rule that the window does not grow. Built headless, in process; no desktop input is sent.
"""
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (keeps config writes off the tracked config.json)

import dearpygui.dearpygui as dpg

from src import gui as g
from src import gui_panels as panels
from src.config import APP_VERSION
from src.gui_tray import RELEASES_URL


def _notice_text() -> str:
    return " ".join((panels.ABOUT_VBCABLE, panels.ABOUT_SUPPORT_LABEL + panels.VBCABLE_URL_TEXT))


class AboutNoticeTextTests(unittest.TestCase):
    """The four points VB-Audio asks for, in the app text (no GUI needed)."""

    def test_notice_names_the_developer(self):
        self.assertIn("by VB-Audio (Vincent Burel)", _notice_text())

    def test_notice_gives_the_official_website(self):
        self.assertIn("www.vb-cable.com", _notice_text())
        self.assertEqual(panels.VBCABLE_URL, "https://www.vb-cable.com")

    def test_notice_says_donationware(self):
        self.assertIn("donationware", _notice_text())

    def test_notice_invites_donation_or_licence(self):
        self.assertIn("Support VB-Audio by donation or licence", _notice_text())

    def test_notice_has_no_long_dashes_or_emoji(self):
        for ch in _notice_text():
            self.assertNotIn(ch, "\u2013\u2014")
            self.assertLess(ord(ch), 0x2190)


class AboutHelpPanelTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.patchers = [
            patch.object(g.GetsuGUI, "_refresh_devices"),
            patch.object(g.threading, "Thread"),
            patch.object(g, "SmartMicRouter"),
            patch.object(g.threading, "Timer"),
        ]
        for p in cls.patchers:
            p.start()
        try:
            app = g.GetsuGUI()
            app.device_map = {"USB Mic": 1, "Laptop Mic": 2}
            app.device_raw = {"USB Mic": "USB Mic", "Laptop Mic": "Laptop Mic"}
            app.is_vbcable_installed = True
            app.build_ui(headless=True)
        except Exception:
            for p in cls.patchers:
                p.stop()
            raise
        cls.app = app
        cls._frames(4)

    @classmethod
    def tearDownClass(cls):
        dpg.destroy_context()
        for p in reversed(cls.patchers):
            p.stop()

    @staticmethod
    def _frames(n=2):
        for _ in range(n):
            dpg.render_dearpygui_frame()

    def test_help_panel_builds_with_the_about_block(self):
        for tag in ("about_vbcable", "about_site_label", "about_vbcable_link_label"):
            self.assertTrue(dpg.does_item_exist(tag), tag)
        self.assertEqual(dpg.get_value("about_vbcable"), panels.ABOUT_VBCABLE)
        self.assertEqual(dpg.get_value("about_site_label"), panels.ABOUT_SUPPORT_LABEL)
        self.assertEqual(dpg.get_value("about_vbcable_link_label"), panels.VBCABLE_URL_TEXT)
        # The version is shown once, by the existing version line of the help panel.
        self.assertEqual(dpg.get_value("help_version"), f"Getsu {APP_VERSION}")

    def test_about_block_is_not_inside_the_help_body(self):
        """help_body must keep fitting its box (existing test); the About text sits below it."""
        ancestors = []
        item = dpg.get_item_parent("about_vbcable")
        while item:
            ancestors.append(item)
            item = dpg.get_item_parent(item)
        self.assertNotIn("help_body", ancestors)

    def test_about_is_fully_visible_and_scrim_stays_clickable_at_the_window_size(self):
        app = self.app
        app._open_panel("help")
        self._frames(4)
        try:
            sheet = app._leaf_rect("sheet_help")
            link = app._item_rect("about_vbcable_link")
            self.assertIsNotNone(link, "website link is clipped")
            self.assertLessEqual(link[1][1], sheet[1][1] + 1.5)
            # The sheet is anchored to the bottom edge; the strip above it is the scrim that closes the panel.
            self.assertGreater(sheet[0][1], 0)
        finally:
            app._close_panels()
            self._frames(2)

    def test_opening_help_does_not_grow_the_window(self):
        app = self.app
        app._close_panels()
        self._frames(2)
        before = dpg.get_viewport_client_height()
        app._open_panel("help")
        self._frames(2)
        self.assertEqual(dpg.get_viewport_client_height(), before)
        app._close_panels()

    def test_link_uses_the_same_opener_as_check_for_updates(self):
        """Both call os.startfile with their own URL; the link is a panel target of the help sheet."""
        app = self.app
        self.assertIn("about_vbcable_link", app._panel_targets.get("help", {}))
        with patch.object(panels.os, "startfile", create=True) as startfile:
            app._panel_targets["help"]["about_vbcable_link"]()
            app.open_releases_page()
        self.assertEqual(startfile.call_args_list[0].args, ("https://www.vb-cable.com",))
        self.assertEqual(startfile.call_args_list[1].args, (RELEASES_URL,))


if __name__ == "__main__":
    unittest.main()

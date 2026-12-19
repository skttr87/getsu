import _isolation  # noqa: F401  (first: keeps this module off the real log and devices)

import re
import unittest

from src.device_labels import (
    base_subtitle,
    split_name,
    strip_ordinal,
    subtitle,
)
from src.devices import DeviceKind


class SplitNameTests(unittest.TestCase):
    def test_realtek_microphone(self):
        self.assertEqual(split_name("Microphone (Realtek(R) Audio)")["title"], "Realtek(R) Audio")

    def test_line_in_twin_keeps_its_own_prefix(self):
        parts = split_name("Line In (Realtek(R) Audio)")
        self.assertEqual(parts["title"], "Realtek(R) Audio")
        self.assertEqual(parts["prefix"], "Line In")

    def test_bluetooth_headset(self):
        self.assertEqual(split_name("Headset (HUAWEI FreeBuds SE 4 ANC)")["title"], "HUAWEI FreeBuds SE 4 ANC")

    def test_cyrillic_name(self):
        self.assertEqual(split_name("Микрофон гарнитуры (Jabra EVOLVE 20 MS)")["title"], "Jabra EVOLVE 20 MS")

    def test_name_without_parentheses_is_the_title(self):
        self.assertEqual(split_name("HUAWEI FreeBuds SE 4 ANC"), {"title": "HUAWEI FreeBuds SE 4 ANC", "prefix": ""})


class SplitNameBracketTests(unittest.TestCase):
    def test_two_groups_title_is_the_last_group(self):
        parts = split_name("Mic in at front panel (Pink) (Realtek(R) Audio)")
        self.assertEqual(parts, {"title": "Realtek(R) Audio", "prefix": "Mic in at front panel (Pink)"})

    def test_two_groups_with_line_in_endpoint_word(self):
        parts = split_name("Line In at rear panel (Blue) (Realtek(R) Audio)")
        self.assertEqual(parts["title"], "Realtek(R) Audio")
        self.assertEqual(parts["prefix"], "Line In at rear panel (Blue)")

    def test_nested_group_inside_the_last_group_stays_whole(self):
        self.assertEqual(split_name("Microphone (Realtek(R) Audio)"), {"title": "Realtek(R) Audio", "prefix": "Microphone"})

    def test_single_group_with_two_nested_groups(self):
        self.assertEqual(split_name("Microphone (A (B) C)"), {"title": "A (B) C", "prefix": "Microphone"})

    def test_no_brackets_is_the_whole_name(self):
        self.assertEqual(split_name("Speakers"), {"title": "Speakers", "prefix": ""})

    def test_unbalanced_brackets_fall_back_to_the_whole_name(self):
        for name in ["Microphone (Realtek(R) Audio", "Mic (a))", "Mic (Pink) (Realtek(R) Audio", ")(", "(("]:
            self.assertEqual(split_name(name), {"title": name, "prefix": ""}, name)

    def test_empty_group_or_no_prefix_falls_back_to_the_whole_name(self):
        self.assertEqual(split_name("Microphone ()"), {"title": "Microphone ()", "prefix": ""})
        self.assertEqual(split_name("(Realtek)"), {"title": "(Realtek)", "prefix": ""})

    def test_empty_string(self):
        self.assertEqual(split_name(""), {"title": "", "prefix": ""})

    def test_ordinal_prefix_case(self):
        parts = split_name("Microphone (2- USB Audio Device)")
        self.assertEqual(parts, {"title": "2- USB Audio Device", "prefix": "Microphone"})
        self.assertEqual(strip_ordinal(parts["title"]), "USB Audio Device")

    def test_ordinal_prefix_with_two_groups(self):
        parts = split_name("Mic in at front panel (Pink) (2- Realtek(R) Audio)")
        self.assertEqual(parts["title"], "2- Realtek(R) Audio")
        self.assertEqual(strip_ordinal(parts["title"]), "Realtek(R) Audio")

    def test_single_group_labels_are_unchanged_from_the_old_pattern(self):
        # The pattern used before the balanced-bracket parser. Single-group names must keep their exact labels.
        old = re.compile(r"^([^()]+?)\s*\((.+)\)\s*$")
        names = [
            "Microphone (Realtek(R) Audio)", "Line In (Realtek(R) Audio)", "Headset (HUAWEI FreeBuds SE 4 ANC)",
            "Microphone (2- MPOW Wireless Gaming Headset)", "Microphone (MPOW Wireless Gaming Headset)",
            "Микрофон гарнитуры (Jabra EVOLVE 20 MS)", "Headset (联想thinkplus-K30)", "Microphone (Realtek(R) Audio) ",
            "Microphone (A (B) C)", "Headset (USB Audio (Gen 2))",
        ]
        for name in names:
            match = old.match(name)
            self.assertIsNotNone(match, name)
            self.assertEqual(split_name(name), {"title": match.group(2).strip(), "prefix": match.group(1).strip()}, name)


class SubtitleTests(unittest.TestCase):
    def test_plain_subtitle_is_the_kind_label(self):
        names = {"Headset (HUAWEI FreeBuds SE 4 ANC)": DeviceKind.BLUETOOTH_HEADSET}
        self.assertEqual(subtitle("Headset (HUAWEI FreeBuds SE 4 ANC)", DeviceKind.BLUETOOTH_HEADSET, names),
                         "Bluetooth headset")

    def test_unknown_kind_uses_the_endpoint_word(self):
        names = {"Line In (Realtek(R) Audio)": DeviceKind.OTHER}
        self.assertEqual(subtitle("Line In (Realtek(R) Audio)", DeviceKind.OTHER, names), "Line In")

    def test_twin_entries_get_the_endpoint_word(self):
        names = {
            "Microphone (Realtek(R) Audio)": DeviceKind.BUILT_IN,
            "Line In (Realtek(R) Audio)": DeviceKind.BUILT_IN,
        }
        self.assertEqual(subtitle("Microphone (Realtek(R) Audio)", DeviceKind.BUILT_IN, names),
                         "Built-in microphone, Microphone")
        self.assertEqual(subtitle("Line In (Realtek(R) Audio)", DeviceKind.BUILT_IN, names),
                         "Built-in microphone, Line In")

    def test_different_kinds_with_same_title_need_no_endpoint_word(self):
        names = {
            "Microphone (Realtek(R) Audio)": DeviceKind.BUILT_IN,
            "Line In (Realtek(R) Audio)": DeviceKind.LINE_IN,
        }
        self.assertEqual(subtitle("Line In (Realtek(R) Audio)", DeviceKind.LINE_IN, names), "Line in")

    def test_base_subtitle_for_usb_headset(self):
        self.assertEqual(base_subtitle("Microphone (MPOW Wireless Gaming Headset)", DeviceKind.USB_HEADSET),
                         "USB headset")

    def test_wired_headset_label(self):
        self.assertEqual(base_subtitle("Headset (Realtek(R) Audio)", DeviceKind.WIRED_HEADSET), "Wired headset")


if __name__ == "__main__":
    unittest.main()

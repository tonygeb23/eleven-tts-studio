import os
import sys
import unittest
from unittest import mock

import wx

from eleven_tts_app import (
    DEFAULT_VOICE_SETTINGS,
    MainFrame,
    default_voice_settings_for_model,
    model_setting_capabilities,
    voice_settings_payload,
)


def gui_display_available():
    return bool(
        os.environ.get("DISPLAY")
        or os.environ.get("WAYLAND_DISPLAY")
        or sys.platform in ("darwin", "win32")
    )


class ModelSettingsTests(unittest.TestCase):
    def test_wayland_display_enables_gui_tests(self):
        with mock.patch.dict(
            os.environ,
            {"DISPLAY": "", "WAYLAND_DISPLAY": "wayland-0"},
        ):
            self.assertTrue(gui_display_available())

    def test_v3_uses_only_stability(self):
        model = {"model_id": "eleven_v3"}

        self.assertEqual(
            default_voice_settings_for_model(model), {"stability": 0.5})
        self.assertEqual(
            voice_settings_payload(model, DEFAULT_VOICE_SETTINGS),
            {"stability": 0.5},
        )
        self.assertTrue(model_setting_capabilities(model)["v3_stability"])

    def test_multilingual_v2_uses_all_documented_settings(self):
        model = {
            "model_id": "eleven_multilingual_v2",
            "can_use_style": True,
            "can_use_speaker_boost": True,
        }

        self.assertEqual(
            voice_settings_payload(model, DEFAULT_VOICE_SETTINGS),
            DEFAULT_VOICE_SETTINGS,
        )

    def test_flash_and_turbo_omit_unsupported_settings(self):
        for model_id in ("eleven_flash_v2_5", "eleven_turbo_v2"):
            with self.subTest(model_id=model_id):
                model = {
                    "model_id": model_id,
                    "can_use_style": False,
                    "can_use_speaker_boost": False,
                }
                self.assertEqual(
                    voice_settings_payload(model, DEFAULT_VOICE_SETTINGS),
                    {"stability": 0.5, "similarity_boost": 0.75, "speed": 1.0},
                )

    def test_future_model_uses_api_capability_flags(self):
        model = {
            "model_id": "eleven_future",
            "can_use_style": True,
            "can_use_speaker_boost": False,
        }

        self.assertEqual(
            voice_settings_payload(model, DEFAULT_VOICE_SETTINGS),
            {
                "stability": 0.5,
                "similarity_boost": 0.75,
                "style": 0.0,
                "speed": 1.0,
            },
        )

    def test_payload_ignores_missing_values(self):
        model = {
            "model_id": "eleven_multilingual_v2",
            "can_use_style": True,
            "can_use_speaker_boost": True,
        }

        self.assertEqual(
            voice_settings_payload(model, {"stability": 0.2}),
            {"stability": 0.2},
        )


@unittest.skipUnless(gui_display_available(),
                     "wxPython GUI tests require a display")
class ModelSettingsGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = wx.App(False)

    def setUp(self):
        with (
            mock.patch("eleven_tts_app.load_config", return_value={}),
            mock.patch("eleven_tts_app.load_history", return_value=[]),
            mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": ""}),
            mock.patch("eleven_tts_app.EMBEDDED_API_KEY", ""),
            mock.patch("eleven_tts_app.save_config"),
            mock.patch.object(MainFrame, "prompt_api_key"),
        ):
            self.frame = MainFrame()
        self.models = [
            {
                "model_id": "eleven_v3",
                "name": "Eleven v3",
                "can_use_style": False,
                "can_use_speaker_boost": False,
            },
            {
                "model_id": "eleven_multilingual_v2",
                "name": "Eleven Multilingual v2",
                "can_use_style": True,
                "can_use_speaker_boost": True,
            },
            {
                "model_id": "eleven_flash_v2_5",
                "name": "Eleven Flash v2.5",
                "can_use_style": False,
                "can_use_speaker_boost": False,
            },
        ]
        self.frame.on_models_loaded(self.models)
        wx.Yield()

    def tearDown(self):
        self.frame.Destroy()
        wx.Yield()

    def test_model_switch_updates_visibility_and_restores_values(self):
        self.frame.stability.SetValue(33)
        self.frame.similarity.SetValue(66)
        self.frame.style.SetValue(22)
        self.frame.speaker_boost.SetValue(False)
        self.frame.speed.SetValue(110)

        self.frame.model_choice.SetSelection(0)
        self.frame.configure_model_settings(self.models[0])
        self.assertTrue(self.frame.v3_stability.IsShownOnScreen())
        for key in ("stability", "similarity_boost", "style",
                    "use_speaker_boost", "speed"):
            control = {
                "stability": self.frame.stability,
                "similarity_boost": self.frame.similarity,
                "style": self.frame.style,
                "use_speaker_boost": self.frame.speaker_boost,
                "speed": self.frame.speed,
            }[key]
            self.assertFalse(control.IsShownOnScreen())

        self.frame.v3_stability.SetSelection(2)
        event = mock.Mock()
        self.frame.on_v3_stability_changed(event)
        self.assertIn("Most stable", self.frame.v3_stability.GetToolTipText())
        self.assertIn("Stability Robust", self.frame.GetStatusBar().GetName())
        event.Skip.assert_called_once_with()
        self.assertEqual(
            self.frame.current_voice_settings(), {"stability": 1.0})
        self.frame.model_choice.SetSelection(1)
        self.frame.configure_model_settings(self.models[1])
        self.assertEqual(self.frame.stability.GetValue(), 33)
        self.assertEqual(self.frame.similarity.GetValue(), 66)
        self.assertEqual(self.frame.style.GetValue(), 22)
        self.assertFalse(self.frame.speaker_boost.GetValue())
        self.assertEqual(self.frame.speed.GetValue(), 110)
        for control in (
            self.frame.stability,
            self.frame.similarity,
            self.frame.style,
            self.frame.speaker_boost,
            self.frame.speed,
        ):
            self.assertTrue(control.IsShownOnScreen())
        self.assertFalse(self.frame.v3_stability.IsShownOnScreen())

        self.frame.model_choice.SetSelection(0)
        self.frame.configure_model_settings(self.models[0])
        self.assertEqual(self.frame.v3_stability.GetStringSelection(), "Robust")

        self.frame.model_choice.SetSelection(2)
        self.frame.configure_model_settings(self.models[2])
        for control in (
            self.frame.stability, self.frame.similarity, self.frame.speed
        ):
            self.assertTrue(control.IsShownOnScreen())
        for control in (
            self.frame.v3_stability,
            self.frame.style,
            self.frame.speaker_boost,
        ):
            self.assertFalse(control.IsShownOnScreen())
        self.frame.stability.SetValue(40)
        self.frame.similarity.SetValue(60)
        self.frame.speed.SetValue(120)
        self.assertEqual(
            self.frame.current_voice_settings(),
            {"stability": 0.4, "similarity_boost": 0.6, "speed": 1.2},
        )

    def test_reset_only_changes_current_model(self):
        self.frame.stability.SetValue(20)
        self.frame.model_choice.SetSelection(0)
        self.frame.configure_model_settings(self.models[0])
        self.frame.v3_stability.SetSelection(2)

        self.frame.reset_settings_btn.SetFocus()
        wx.Yield()
        self.frame.on_reset_settings(None)
        wx.Yield()
        self.assertEqual(self.frame.v3_stability.GetStringSelection(), "Natural")
        self.assertIn("Balanced and neutral",
                      self.frame.v3_stability.GetToolTipText())
        self.assertIs(wx.Window.FindFocus(), self.frame.reset_settings_btn)
        self.assertIn("reset", self.frame.GetStatusBar().GetName())

        self.frame.model_choice.SetSelection(1)
        self.frame.configure_model_settings(self.models[1])
        self.assertEqual(self.frame.stability.GetValue(), 20)

    def test_refresh_preserves_settings_for_a_temporarily_missing_model(self):
        self.frame.model_choice.SetSelection(0)
        self.frame.configure_model_settings(self.models[0])
        self.frame.v3_stability.SetSelection(2)

        self.frame.on_models_loaded([self.models[1]])
        self.frame.on_models_loaded(self.models)
        self.frame.model_choice.SetSelection(0)
        self.frame.configure_model_settings(self.models[0])

        self.assertEqual(self.frame.v3_stability.GetStringSelection(), "Robust")

    def test_default_layout_keeps_editor_large(self):
        self.assertGreaterEqual(self.frame.text_ctrl.GetSize().height, 200)

    def test_new_setting_mnemonics_are_unique(self):
        labels = []
        pending = [self.frame]
        while pending:
            window = pending.pop()
            pending.extend(window.GetChildren())
            if hasattr(window, "GetLabel"):
                labels.append(window.GetLabel().lower())

        menu_bar = self.frame.GetMenuBar()
        for index in range(menu_bar.GetMenuCount()):
            labels.append(menu_bar.GetMenuLabel(index).lower())
            labels.extend(
                item.GetItemLabel().lower()
                for item in menu_bar.GetMenu(index).GetMenuItems()
            )

        self.assertEqual(sum("&u" in label for label in labels), 1)
        self.assertEqual(sum("&o" in label for label in labels), 1)

        self.frame.text_ctrl.SetFocus()
        simulator = wx.UIActionSimulator()
        simulator.KeyDown(wx.WXK_ALT)
        simulator.Char(ord("U"))
        simulator.KeyUp(wx.WXK_ALT)
        wx.Yield()
        self.assertIs(wx.Window.FindFocus(), self.frame.speed)

    def test_option_u_is_not_intercepted_on_macos(self):
        self.frame.text_ctrl.SetFocus()
        event = mock.Mock()
        event.GetModifiers.return_value = wx.MOD_ALT
        event.GetKeyCode.return_value = ord("U")

        with mock.patch("eleven_tts_app.wx.Platform", "__WXMAC__"):
            self.frame.on_char_hook(event)

        event.Skip.assert_called_once_with()
        self.assertIs(wx.Window.FindFocus(), self.frame.text_ctrl)

    def test_altgr_u_is_not_intercepted(self):
        self.frame.text_ctrl.SetFocus()
        event = mock.Mock()
        event.GetModifiers.return_value = wx.MOD_ALTGR
        event.GetKeyCode.return_value = ord("U")

        self.frame.on_char_hook(event)

        event.Skip.assert_called_once_with()
        self.assertIs(wx.Window.FindFocus(), self.frame.text_ctrl)


if __name__ == "__main__":
    unittest.main()

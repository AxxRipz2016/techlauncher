import unittest
from unittest import mock

from techlauncher.gui import App


class ModernBridgeTest(unittest.TestCase):
    def test_only_known_actions_are_dispatched(self):
        app = App.__new__(App)
        for name in ("_show_legacy_game", "_show_flathub_from_modern", "_obs_install", "_obs_run", "_app_install", "_app_run", "_hiddify_install", "_hiddify_run"):
            setattr(app, name, mock.Mock())
        app.root = mock.Mock()
        app._modern_action("game_scp")
        app._show_legacy_game.assert_called_once_with(1)
        app._modern_action("run_obs")
        app._obs_run.assert_called_once_with()
        app._modern_action("unknown;run_obs")
        app._obs_run.assert_called_once_with()

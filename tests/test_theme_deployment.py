"""Offline integration checks using real Git repositories and plugin files.

Initialize the submodules before running these tests. Set
THEME_TEST_PLUGIN_SOURCE to a Catppuccin checkout, or install it with the
preparation script. Run: python3 -B -m unittest discover -s tests -v
"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1]
FLAVORS = ("mercury", "mars", "jupiter", "neptune")


class ThemeDeploymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = Path(os.environ.get(
            "THEME_TEST_PLUGIN_SOURCE", str(Path.home() / ".config/tmux/plugins/tmux")
        )).resolve()
        for required in (SOURCE / "themes/.git",
                         SOURCE / "dotfiles/default/tmux/plugins/tpm/.git",
                         cls.plugin / "catppuccin.tmux"):
            if not required.exists():
                raise RuntimeError(f"Test dependency is missing: {required}. Run the preparation script first.")

    def run_command(self, *args, check=True, cwd=None):
        return subprocess.run(args, cwd=cwd, env=self.environment, check=check,
                              text=True, capture_output=True, timeout=30)

    def setUp(self):
        scratch = SOURCE / ".scratch"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="theme test ", dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "nix-config"
        self.config = self.root / "jorge/.config"
        # Network access is disabled. The only URL rewrite supplies the real
        # Catppuccin repository from the local test dependency.
        self.environment = dict(os.environ, GIT_ALLOW_PROTOCOL="file",
                                GIT_CONFIG_COUNT="2", GIT_TERMINAL_PROMPT="0")
        self.environment["GIT_CONFIG_KEY_0"] = f"url.{self.plugin.as_uri()}.insteadOf"
        self.environment["GIT_CONFIG_VALUE_0"] = "https://github.com/catppuccin/tmux"
        tmux_test = SOURCE / "dotfiles/default/tmux/plugins/tpm/lib/tmux-test"
        self.environment["GIT_CONFIG_KEY_1"] = f"url.{tmux_test.as_uri()}.insteadOf"
        self.environment["GIT_CONFIG_VALUE_1"] = "https://github.com/tmux-plugins/tmux-test.git"
        self.run_command("git", "clone", "--quiet", "--no-hardlinks", str(SOURCE), str(self.repo))
        shutil.copytree(SOURCE / "scripts", self.repo / "scripts", dirs_exist_ok=True)
        shutil.copyfile(SOURCE / ".gitmodules", self.repo / ".gitmodules")
        self.pin = self.run_command("git", "-C", str(SOURCE / "themes"), "rev-parse", "HEAD").stdout.strip()
        for name, path in (("themes", "themes"),
                           ("dotfiles/default/tmux/plugins/tpm", "dotfiles/default/tmux/plugins/tpm")):
            self.run_command("git", "config", "-f", str(self.repo / ".gitmodules"),
                             f"submodule.{name}.url", str(SOURCE / path))
        self.run_command("git", "-C", str(self.repo), "add", ".gitmodules")
        self.run_command("git", "-C", str(self.repo), "update-index", "--add", "--cacheinfo",
                         f"160000,{self.pin},themes")

    def prepare(self, config=None, check=True):
        return self.run_command("bash", str(self.repo / "scripts/prepare-dotfiles.sh"),
                                str(config or self.config), check=check)

    def assert_links(self, config):
        for flavor in FLAVORS:
            link = config / f"tmux/plugins/tmux/themes/catppuccin_{flavor}_tmux.conf"
            expected = self.repo / f"themes/ports/tmux/dist/catppuccin_{flavor}_tmux.conf"
            self.assertTrue(link.is_symlink())
            self.assertEqual(link.resolve(), expected)
            self.assertEqual(link.read_bytes(), expected.read_bytes())

    def test_fresh_setup_for_both_users_and_repeated_apply(self):
        for user in ("eksno", "jorge"):
            config = self.root / user / ".config"
            self.prepare(config)
            self.assert_links(config)
            self.assertTrue((config / "tmux/plugins/tpm/tpm").is_file())
            self.prepare(config)
            self.assert_links(config)
        actual = self.run_command("git", "-C", str(self.repo / "themes"), "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(actual, self.pin)

    def test_dirty_theme_edits_are_preserved(self):
        self.prepare()
        theme = self.repo / "themes/ports/tmux/dist/catppuccin_neptune_tmux.conf"
        edited = theme.read_text() + "\n# Local edit for this test.\n"
        theme.write_text(edited)
        result = self.prepare(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("uncommitted changes", result.stderr)
        self.assertEqual(theme.read_text(), edited)

    def test_dirty_plugin_edits_are_preserved(self):
        self.prepare()
        plugin = self.config / "tmux/plugins/tmux/catppuccin.tmux"
        edited = plugin.read_text() + "\n# Local edit for this test.\n"
        plugin.write_text(edited)
        result = self.prepare(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a clean Git checkout", result.stderr)
        self.assertEqual(plugin.read_text(), edited)

    def test_failed_fetch_stops_before_plugin_installation(self):
        self.run_command("git", "config", "-f", str(self.repo / ".gitmodules"),
                         "submodule.themes.url", str(self.root / "missing-repository"))
        result = self.prepare(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Dotfile preparation failed", result.stderr)
        self.assertFalse(self.config.exists())

    def test_partial_plugin_directory_is_preserved(self):
        plugin = self.config / "tmux/plugins/tmux"
        plugin.mkdir(parents=True)
        marker = plugin / "local-file"
        marker.write_text("Keep this file.\n")
        result = self.prepare(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Theme plugin installation failed", result.stderr)
        self.assertEqual(marker.read_text(), "Keep this file.\n")

    def test_missing_theme_stops_before_replacing_existing_links(self):
        self.prepare()
        destination = self.config / "tmux/plugins/tmux/themes"
        old_theme = self.root / "old-theme.conf"
        old_theme.write_text("# Old theme\n")
        for flavor in FLAVORS:
            link = destination / f"catppuccin_{flavor}_tmux.conf"
            link.unlink()
            link.symlink_to(old_theme)
        (self.repo / "themes/ports/tmux/dist/catppuccin_neptune_tmux.conf").unlink()
        result = self.run_command("bash", str(self.repo / "scripts/link-tmux-themes.sh"),
                                  str(self.repo), str(self.config), check=False)
        self.assertNotEqual(result.returncode, 0)
        for flavor in FLAVORS:
            self.assertEqual((destination / f"catppuccin_{flavor}_tmux.conf").resolve(), old_theme)


if __name__ == "__main__":
    unittest.main()

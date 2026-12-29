"""Run with python3 -m unittest discover -s dotfiles/default/tmux/scripts."""

import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "paste_mosh_image", Path(__file__).with_name("paste-mosh-image.py")
)
paste_image = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paste_image)


class PasteTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def tmux(*args, **kwargs):
            self.calls.append((args, kwargs))
            if args[3:5] == ("display-message", "-p"):
                return subprocess.CompletedProcess(args, 0, b"/dev/pts/99\n", b"")
            if args[3] in ("send-keys", "display-message", "load-buffer", "paste-buffer"):
                return subprocess.CompletedProcess(args, 0, b"", b"")
            raise AssertionError(args)

        def environment_or_cleanup(args, **kwargs):
            if args[3] == "show-environment":
                return subprocess.CompletedProcess(args, 1, b"", b"unknown variable")
            if args[3] == "delete-buffer":
                return subprocess.CompletedProcess(args, 0, b"", b"")
            raise AssertionError(args)

        self.enterContext(patch.object(paste_image, "run", side_effect=tmux))
        self.enterContext(patch.object(paste_image.subprocess, "run", side_effect=environment_or_cleanup))
        self.target = self.enterContext(patch.object(
            paste_image, "mosh_target", return_value=("123", "456", "pluto")
        ))
        self.clipboard = self.enterContext(patch.object(
            paste_image, "clipboard_image", return_value=(b"test image", "png")
        ))
        self.upload = self.enterContext(patch.object(
            paste_image, "upload", return_value=b"/tmp/mosh-clipboard.test/clipboard.png"
        ))

    def commands(self, command):
        return [(args, kwargs) for args, kwargs in self.calls if args[3] == command]

    def test_non_mosh_passes_ctrl_v_without_reading_clipboard(self):
        self.target.return_value = None
        paste_image.paste("/tmp/test-socket", "%99")
        self.clipboard.assert_not_called()
        self.upload.assert_not_called()
        self.assertEqual(self.commands("send-keys")[0][0][-1], "C-v")

    def test_text_passes_ctrl_v_without_upload(self):
        self.clipboard.return_value = None
        paste_image.paste("/tmp/test-socket", "%99")
        self.upload.assert_not_called()
        self.assertEqual(len(self.commands("send-keys")), 1)

    def test_image_pastes_exact_path_with_bracketed_paste_without_enter(self):
        paste_image.paste("/tmp/test-socket", "%99")
        self.upload.assert_called_once_with("pluto", b"test image", "png")
        self.assertEqual(self.commands("load-buffer")[0][1]["input"], self.upload.return_value)
        args = self.commands("paste-buffer")[0][0]
        self.assertIn("-p", args)
        self.assertIn("-d", args)
        self.assertEqual(args[-2:], ("-t", "%99"))
        self.assertFalse(self.commands("send-keys"))
        # Printing a format query is silent; status messages freeze pane
        # updates unless explicitly configured otherwise.
        messages = [args for args, _ in self.commands("display-message") if "-p" not in args]
        self.assertEqual(messages, [])

    def test_failed_upload_never_pastes_a_path_or_ctrl_v(self):
        self.upload.side_effect = subprocess.CalledProcessError(255, ["ssh"])
        paste_image.paste("/tmp/test-socket", "%99")
        self.assertFalse(self.commands("load-buffer"))
        self.assertFalse(self.commands("send-keys"))
        error_args = self.commands("display-message")[-1][0]
        self.assertIn("Image paste failed", error_args[-1])
        self.assertIn("-C", error_args)

    def test_replaced_mosh_process_never_receives_late_paste(self):
        self.target.side_effect = [("123", "456", "pluto"), ("123", "789", "pluto")]
        paste_image.paste("/tmp/test-socket", "%99")
        self.assertFalse(self.commands("load-buffer"))
        self.assertIn("session changed", self.commands("display-message")[-1][0][-1])


class UploadTests(unittest.TestCase):
    def test_upload_binary_stdin_and_disable_configured_forwarding(self):
        image = b"\x89PNG\x00\xff\n"
        path = b"/tmp/mosh-clipboard.Abc123/clipboard.png"
        response = subprocess.CompletedProcess([], 0, b"login banner\nMOSH_IMAGE=" + path + b"\n", b"")
        with patch.object(paste_image.subprocess, "run", return_value=response) as ssh:
            self.assertEqual(paste_image.upload("jonas@pluto", image, "png"), path)
        args, kwargs = ssh.call_args
        self.assertEqual(kwargs["input"], image)
        self.assertIn("ClearAllForwardings=yes", args[0])
        self.assertIn("BatchMode=yes", args[0])
        self.assertEqual(args[0][-2], "jonas@pluto")

    def test_invalid_remote_output_is_not_pasted_as_terminal_input(self):
        response = subprocess.CompletedProcess([], 0, b"MOSH_IMAGE=/tmp/image.png\nrun something\n", b"")
        with patch.object(paste_image.subprocess, "run", return_value=response):
            with self.assertRaises(ValueError):
                paste_image.upload("pluto", b"image", "png")


if __name__ == "__main__":
    unittest.main()

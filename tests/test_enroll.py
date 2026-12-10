import contextlib
import hashlib
import importlib.util
import io
from email.message import Message
from pathlib import Path
import shlex
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from urllib import request, response


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("hearth_enroll", ROOT / "tools/hearth-enroll.py")
enroll = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(enroll)


class CressetTransport(request.HTTPSHandler):
    def __init__(self, status):
        super().__init__()
        self.status = status
        self.requests = []

    def https_open(self, request):
        self.requests.append((request.full_url, request.get_header("Authorization")))
        headers = Message()
        status = self.status if request.host == "cresset.example" else 200
        if status == 302:
            headers["Location"] = "https://redirect.example/capture"
        reply = response.addinfourl(io.BytesIO(b'{"token": "send-token"}'), headers, request.full_url, status)
        reply.msg = "test response"
        return reply


class MintTests(unittest.TestCase):
    def test_redirect_does_not_receive_the_admin_bearer(self):
        transport = CressetTransport(302)
        build_opener = request.build_opener

        def opener(*handlers):
            return build_opener(transport, *handlers)

        errors = io.StringIO()
        with patch.object(request, "build_opener", side_effect=opener), \
                patch.object(request, "_opener", opener()), \
                contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as failure:
            enroll.mint_source("https://cresset.example", "admin-token", "hearth-box")
        self.assertEqual(failure.exception.code, 1)
        self.assertIn("HTTP 302", errors.getvalue())
        self.assertEqual(transport.requests, [("https://cresset.example/v1/sources", "Bearer admin-token")])

    def test_conflict_has_a_clear_message(self):
        opener = request.build_opener(CressetTransport(409))
        errors = io.StringIO()
        with patch.object(request, "build_opener", return_value=opener), \
                patch.object(request, "_opener", opener), \
                contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            enroll.mint_source("https://cresset.example", "admin-token", "hearth-box")
        self.assertIn("a notification relay source named hearth-box already exists", errors.getvalue())

    def test_plan_rejects_https_without_a_hostname(self):
        for url in ("https:///missing-host", "https://[unclosed", "http://cresset.example"):
            with self.subTest(url=url), patch.object(sys, "argv", ["hearth-enroll", "box", "--user", "user",
                                                                  "--cresset-url", url, "--plan"]), \
                    contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as failure:
                    enroll.main()
                self.assertEqual(failure.exception.code, 1)


class FakeSSH:
    staging = "/tmp/hearth-enroll.ABCDE12345"

    def __init__(self, failure=None, remote_key=None, remote_os="Linux"):
        self.failure = failure
        self.remote_key = remote_key
        self.remote_os = remote_os
        if remote_os == "Darwin":
            self.staging = "/private" + self.staging
        self.calls = []
        self.payload = None
        self.key = None

    def __call__(self, host, command, data=None, *, stdin=None):
        self.calls.append(command)
        output = b""
        if "mktemp -d" in command:
            step = "staging"
            output = (self.remote_os + "\n" + self.staging + "\n").encode("ascii")
        elif "cat >" in command and "admin-key.pub" in command:
            step = "key"
            self.key = data
        elif "cat >" in command:
            step = "token"
        elif "tar -xf" in command:
            step = "payload"
            self.payload = stdin.read()
        elif command.startswith(("sha256sum ", "shasum -a 256 ")):
            step = "checksum"
            key = self.key if self.remote_key is None else self.remote_key
            output = hashlib.sha256(key).hexdigest().encode("ascii") + b"  admin-key.pub\n"
        elif "install-linux.sh" in command or "install-macos.sh" in command:
            step = "installer"
        elif command.endswith("hearth doctor"):
            step = "doctor"
        elif command.startswith("rm -rf ") or "shred -u" in command:
            step = "cleanup"
        else:
            raise AssertionError(command)
        return enroll.subprocess.CompletedProcess(command, int(self.failure == step), output, b"")


class EnrollmentTests(unittest.TestCase):
    def test_enrollment_without_a_relay_skips_token_creation_and_upload(self):
        remote = FakeSSH()
        args = ["hearth-enroll", "box", "--user", "user"]
        with patch.object(sys, "argv", args), patch.dict(enroll.os.environ, HEARTH_CRESSET_URL=""), \
                patch.object(enroll, "mint_source") as mint, patch.object(enroll, "admin_token") as admin, \
                patch.object(enroll, "ssh", remote), patch.object(enroll, "copy_payload", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(enroll.main(), 0)
        mint.assert_not_called()
        admin.assert_not_called()
        self.assertEqual(len(remote.calls), 4)
        self.assertNotIn("cresset", " ".join(remote.calls).lower())
        self.assertTrue(remote.calls[-1].startswith("rm -rf "))

    def test_local_plan_and_help_hide_relay_options(self):
        for flag in ("--plan", "--help"):
            args = ["hearth-enroll", "box", "--user", "user", flag]
            output = io.StringIO()
            with self.subTest(flag=flag), patch.object(sys, "argv", args), \
                    patch.dict(enroll.os.environ, HEARTH_CRESSET_URL=""), contextlib.redirect_stdout(output):
                if flag == "--plan":
                    self.assertEqual(enroll.main(), 0)
                else:
                    with self.assertRaises(SystemExit) as result:
                        enroll.main()
                    self.assertEqual(result.exception.code, 0)
            self.assertNotIn("cresset", output.getvalue().lower())
            self.assertNotIn("--admin-token-command", output.getvalue())

    def run_enrollment(self, remote, expected_error):
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / "key.pub"
            key.write_bytes(b"ssh-ed25519 sample-key\n")
            args = ["hearth-enroll", "box", "--user", "user", "--cresset-url", "https://cresset.example",
                    "--ssh-admin-key", str(key)]
            errors = io.StringIO()
            with patch.object(sys, "argv", args), patch.object(enroll, "admin_token", return_value="admin-token"), \
                    patch.object(enroll, "mint_source", return_value="send-token"), \
                    patch.object(enroll, "ssh", remote), patch.object(enroll, "copy_payload", return_value=True) as copy, \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors), \
                    self.assertRaises(SystemExit) as failure:
                enroll.main()
            self.assertEqual(failure.exception.code, 1)
            self.assertIn(expected_error, errors.getvalue())
            copy.assert_called_once_with("box", remote.staging + "/payload")

    def test_installer_failure_cleans_up_private_staging(self):
        remote = FakeSSH(failure="installer")
        self.run_enrollment(remote, "the installer failed")
        staging, *commands = remote.calls
        self.assertIn("mktemp -d", staging)
        self.assertEqual(sum("mktemp -d" in command for command in remote.calls), 1)
        for command in commands:
            self.assertNotIn("~/", command)
            paths = [arg for arg in shlex.split(command) if arg.startswith("/")]
            self.assertTrue(paths)
            self.assertTrue(all(path == remote.staging or path.startswith(remote.staging + "/") for path in paths))
        installer = shlex.split(commands[-2])
        for option, suffix in (("--payload", "payload"), ("--cresset-token-file", "cresset-token"),
                               ("--ssh-admin-key", "admin-key.pub")):
            self.assertEqual(installer[installer.index(option) + 1], remote.staging + "/" + suffix)
        self.assertEqual(shlex.split(commands[-1]), ["rm", "-rf", "--", remote.staging])

    def test_darwin_uses_the_mac_installer_and_bsd_commands(self):
        remote = FakeSSH(failure="installer", remote_os="Darwin")
        self.run_enrollment(remote, "the installer failed")
        self.assertIn("uname -s", remote.calls[0])
        self.assertIn("mktemp -d", remote.calls[0])
        self.assertIn("shasum -a 256 " + remote.staging + "/admin-key.pub", remote.calls)
        self.assertIn("./installer/install-macos.sh", shlex.split(remote.calls[-2]))
        self.assertEqual(shlex.split(remote.calls[-1]), ["rm", "-rf", remote.staging])

    def test_key_upload_failure_and_checksum_mismatch_stop_the_install(self):
        for remote, error in ((FakeSSH(failure="key"), "could not upload the admin public key"),
                              (FakeSSH(failure="checksum"), "could not verify the admin public key"),
                              (FakeSSH(remote_key=b"different key"), "admin public key checksum did not match")):
            with self.subTest(error=error):
                self.run_enrollment(remote, error)
                self.assertFalse(any("install-linux.sh" in command for command in remote.calls))
                self.assertEqual(shlex.split(remote.calls[-1]), ["rm", "-rf", "--", remote.staging])

    def test_payload_contains_only_installer_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for filename in ("src/hearth/core.py", "src/hearth/__pycache__/core.pyc", "src/.private",
                             "installer/unit", "hermes-skill/SKILL.md", "vendor/client.py", "README.md",
                             ".env", "notes.txt", "tests/test.py", "tools/enroll.py"):
                path = root / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            remote = FakeSSH()
            destination = remote.staging + "/payload"
            with patch.object(enroll, "ROOT", root), patch.object(enroll, "ssh", remote):
                self.assertTrue(enroll.copy_payload("box", destination))
            with tarfile.open(fileobj=io.BytesIO(remote.payload)) as archive:
                self.assertCountEqual(archive.getnames(), ["src", "src/hearth", "src/hearth/core.py", "installer",
                                                           "installer/unit", "hermes-skill", "hermes-skill/SKILL.md",
                                                           "vendor", "vendor/client.py", "README.md"])
            self.assertEqual([arg for arg in shlex.split(remote.calls[0]) if arg.startswith("/")],
                             [destination, destination])

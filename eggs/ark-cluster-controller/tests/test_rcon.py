import copy
import pathlib
import socket
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

import paths
from test_controller import CONFIG, FakeApi, module


def packet(rid, kind, message=b""):
    payload = struct.pack("<ii", rid, kind) + message + b"\x00\x00"
    return struct.pack("<i", len(payload)) + payload


class RconTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        (self.root / "rcon.island.key").write_bytes(b"test-password\n")
        self.rcon = module.RconClient(self.root)

    def serve(self, behavior, expected_error=None, call=None):
        call = call or (lambda spec: self.rcon.save_world("island", spec, timeout=2))
        errors = []
        sent = []
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(4)
            port = listener.getsockname()[1]
            def respond():
                try:
                    sock, _ = listener.accept()
                    with sock:
                        deadline = self.rcon.clock() + 3
                        auth = self.rcon.read_packet(sock, deadline)
                        sent.append(auth)
                        behavior(sock, deadline, sent)
                except Exception as exc:
                    errors.append(exc)
            worker = threading.Thread(target=respond)
            worker.start()
            try:
                spec = {"rcon_host": "127.0.0.1", "rcon_port": port}
                if expected_error:
                    with self.assertRaises(expected_error):
                        call(spec)
                else:
                    call(spec)
            finally:
                worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(sent[0], (1, 3, b"test-password"))
            return sent

    def test_day_goes_on_when_the_weather_does_not_listen(self):
        sent = []

        def request(name, spec, command, *, timeout, allow_empty):
            sent.append(command)
            if command == b"ce stopfog":
                raise RuntimeError("no answer")
            return b"Server received,\nBut no response!! \x07"
        self.rcon._request = request
        answers = dict(self.rcon.make_day("island", {}))
        self.assertEqual(sent[0], b"SetTimeOfDay 08:00")
        self.assertEqual(len(sent), 7)
        self.assertEqual((answers["ce stopfog"], answers["ce stoprain"]), ("no answer", "Server received, But no response!!"))

    def test_positive_response_new_session(self):
        def respond(sock, deadline, sent):
            # Some servers send an empty response before the auth response.
            sock.sendall(packet(1, 0) + packet(1, 2))
            sent.append(self.rcon.read_packet(sock, deadline))
            response = packet(2, 0, b"World Saved\r\n")
            for part in (response[:2], response[2:6], response[6:]):
                sock.sendall(part)
        for _ in range(2):
            sent = self.serve(respond)
            self.assertEqual(sent[1], (2, 2, b"SaveWorld"))

    def test_announcement_is_one_safe_command(self):
        def respond(sock, deadline, sent):
            sock.sendall(packet(1, 2))
            sent.append(self.rcon.read_packet(sock, deadline))
            sock.sendall(packet(2, 0, b"Server received, But no response!!"))
        sent = self.serve(respond, call=lambda spec: self.rcon.announce("island", spec, " Caf\u00e9 \u2019s avonds  open "))
        self.assertEqual(sent[1], (2, 2, b"Broadcast Cafe 's avonds open"))

    def test_rejected_auth_does_not_send_save(self):
        def respond(sock, deadline, sent):
            sock.sendall(packet(-1, 2))
        sent = self.serve(respond, RuntimeError)
        self.assertEqual(len(sent), 1)

    def test_bad_reply(self):
        def respond(sock, deadline, sent):
            sock.sendall(packet(1, 2))
            sent.append(self.rcon.read_packet(sock, deadline))
            sock.sendall(packet(2, 0, b"Unknown command"))
        self.serve(respond, RuntimeError)

    def test_disconnect_before_save_confirmation(self):
        def respond(sock, deadline, sent):
            sock.sendall(packet(1, 2))
            sent.append(self.rcon.read_packet(sock, deadline))
        self.serve(respond, RuntimeError)

    def test_wrong_response_id(self):
        def respond(sock, deadline, sent):
            sock.sendall(packet(1, 2))
            sent.append(self.rcon.read_packet(sock, deadline))
            sock.sendall(packet(17, 0, b"World Saved"))
        self.serve(respond, ValueError)

    def test_malformed_packet_length(self):
        def respond(sock, deadline, sent):
            sock.sendall(struct.pack("<i", 999999))
        self.serve(respond, ValueError)

    def test_missing_endpoint_and_key_fail_without_network(self):
        with patch.object(module.socket, "getaddrinfo") as resolve:
            with self.assertRaises(ValueError):
                self.rcon.save_world("island", {})
            with self.assertRaises(RuntimeError):
                self.rcon.save_world("ragnarok", {"rcon_host": "127.0.0.1", "rcon_port": 27020})
            resolve.assert_not_called()

    def test_refuse_public_rcon_even_if_dns_returns_private_too(self):
        answers = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 27020)),
                   (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 27020))]
        with patch.object(module.socket, "getaddrinfo", return_value=answers), patch.object(module.socket, "socket") as sock:
            with self.assertRaises(ValueError):
                self.rcon.save_world("island", {"rcon_host": "example.invalid", "rcon_port": 27020})
            sock.assert_not_called()

    def test_no_console_fallback_or_stop_after_unconfirmed_save(self):
        cfg = copy.deepcopy(CONFIG)
        api = FakeApi()
        ctl = module.Controller(cfg, api, rcon=self.rcon, sleep=lambda _: None, log=lambda _: None)
        self.assertFalse(ctl.run_target("stop", "all"))
        self.assertFalse(ctl.run_target("restart", "all"))
        self.assertFalse(ctl.run_target("save", "all"))
        self.assertEqual(api.events, [])


if __name__ == "__main__":
    unittest.main()

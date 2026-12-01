import errno
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cilium_tcp_probe import probe


class TcpProbeTest(unittest.TestCase):
    def test_loopback_connection_and_refusal(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            host, port = listener.getsockname()
            self.assertEqual(probe(host, port), 'refused')
            listener.listen()
            self.assertEqual(probe(host, port), 'connected')
            listener.settimeout(1)
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(1)
                self.assertEqual(connection.recv(1), b'')

    def test_timeout_and_unreachable_are_distinct(self):
        for error, expected in (
            (TimeoutError(), 'timeout'),
            (OSError(errno.ETIMEDOUT, 'timeout'), 'timeout'),
            (OSError(errno.ENETUNREACH, 'unreachable'), 'error'),
        ):
            with self.subTest(error=error), patch('socket.socket') as sock:
                sock.return_value.__enter__.return_value.connect.side_effect = error
                self.assertEqual(probe('127.0.0.1', 8080), expected)

    def test_invalid_arguments(self):
        for host, port in (('example.invalid', 8080), ('127.0.0.1', 0)):
            with self.subTest(host=host, port=port), self.assertRaises(ValueError):
                probe(host, port)

    def test_cli_reports_refusal_as_a_single_result(self):
        script = Path(__file__).resolve().parents[1] / 'cilium_tcp_probe.py'
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            host, port = listener.getsockname()
            result = subprocess.run(
                [sys.executable, str(script), host, str(port)],
                capture_output=True, text=True, timeout=5,
            )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, 'refused\n')
        self.assertEqual(result.stderr, '')

    def test_cli_reports_invalid_input_as_an_error(self):
        script = Path(__file__).resolve().parents[1] / 'cilium_tcp_probe.py'
        result = subprocess.run(
            [sys.executable, str(script), 'example.invalid', '8080'],
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, '')
        self.assertIn('Probe error:', result.stderr)

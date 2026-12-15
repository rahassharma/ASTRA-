import http.client
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import astra_uno_compiler as compiler


def zipped(files):
    buf = io.BytesIO()
    with ZipFile(buf, 'w') as z:
        for name, data in files:
            z.writestr(name, data)
    return buf.getvalue()


class CompilerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)
        self.valid = zipped([('Node/Node.ino', b'void setup(){}'), ('Node/arduino_secrets.h', b'secret')])

    def test_unpacks_and_clears_old_files(self):
        target = compiler.extract_sketch(self.valid, self.root)
        self.assertEqual((target / 'arduino_secrets.h').read_bytes(), b'secret')
        compiler.extract_sketch(zipped([('Node/Node.ino', b'new')]), self.root)
        self.assertFalse((target / 'arduino_secrets.h').exists())

    def test_starter_zip_with_setup_page_is_supported(self):
        bundle = Path(__file__).resolve().parent.parent / 'ASTRA-UNO-R4-Setup.zip'
        target = compiler.extract_sketch(bundle.read_bytes(), self.root)
        self.assertTrue((target / (target.name + '.ino')).exists())
        self.assertTrue((target / 'arduino_secrets.h').exists())

    def test_rejects_unsafe_and_ambiguous_archives(self):
        for entries in ([('../outside', b'x')], [('C:/evil', b'x')],
                        [('Node/Node.ino', b'x'), ('Node/Node.ino', b'y')],
                        [('one.ino', b'x'), ('two.ino', b'y')],
                        [('Node/Node.ino', b'x'), ('Node/../../escape', b'x')]):
            with self.subTest(entries=entries), self.assertRaises(compiler.BuildError):
                compiler.extract_sketch(zipped(entries), self.root)
        self.assertFalse((self.root.parent / 'outside').exists())

    def test_compile_selects_only_application_binary_and_invalidates_stale_sketch_objects(self):
        build = self.root / 'build/sketch'
        build.mkdir(parents=True)
        (build / 'orphan.o').write_text('stale')
        (self.root / 'project-name').write_text('Node')
        def fake_run(args, **kwargs):
            self.assertFalse((build / 'orphan.o').exists())
            self.assertIn(compiler.FQBN, args)
            output = Path(args[args.index('--build-path') + 1])
            output.mkdir(parents=True, exist_ok=True)
            (output / 'Node.ino.bin').write_bytes(b'application')
            (output / 'Node.ino.hex').write_bytes(b'not the bin')
            return SimpleNamespace(returncode=0, stdout=b'OK')
        with patch.object(compiler.subprocess, 'run', side_effect=fake_run):
            self.assertEqual(compiler.compile_zip(self.valid, self.root), b'application')

    def test_missing_compiler_has_actionable_error(self):
        with patch.object(compiler.subprocess, 'run', side_effect=FileNotFoundError):
            with self.assertRaisesRegex(compiler.BuildError, 'arduino-cli not found'):
                compiler.compile_zip(self.valid, self.root)

    def test_http_requires_origin_and_session_token(self):
        handler = compiler.make_handler(self.root, 'test-token', 0, 'cli')
        server = compiler.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        # Recreate handler with the selected port so Host checks use the real port.
        port = server.server_port
        server.RequestHandlerClass = compiler.make_handler(self.root, 'test-token', port, 'cli')
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def req(method, path, body=b'', headers=None):
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            c.request(method, path, body, headers or {})
            r = c.getresponse(); data = r.read(); c.close()
            return r.status, data
        status, page = req('GET', '/')
        self.assertEqual(status, 200); self.assertIn(b'test-token', page)
        headers = {'Content-Type': 'application/zip', 'Origin': f'http://127.0.0.1:{port}', 'X-Astra-Token': 'wrong'}
        self.assertEqual(req('POST', '/compile', self.valid, headers)[0], 403)
        headers['X-Astra-Token'] = 'test-token'
        headers['Origin'] = 'https://evil.invalid'
        self.assertEqual(req('POST', '/compile', self.valid, headers)[0], 403)
        headers['Origin'] = f'http://127.0.0.1:{port}'
        with patch.object(compiler, 'compile_zip', return_value=b'firmware'):
            self.assertEqual(req('POST', '/compile', self.valid, headers), (200, b'firmware'))
        self.assertEqual(req('GET', '/', headers={'Host': 'evil.invalid'})[0], 404)


if __name__ == '__main__':
    unittest.main()

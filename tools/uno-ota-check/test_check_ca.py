"""Real local TLS handshakes with disposable certificates; no external server."""
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from check_ca import get_ota_ca, check_tls
from find_trusted_root import verified_root

class CertificateCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.p = Path(cls.tmp.name)
        for name in ('good','wrong'):
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes',
                '-keyout',str(cls.p/(name+'.key')),'-out',str(cls.p/(name+'.pem')),
                '-days','1','-subj','/CN=localhost',
                '-addext','subjectAltName=DNS:localhost',
                '-addext','basicConstraints=critical,CA:TRUE'],
                check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()
    def start_server(self):
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(1)
        port=listener.getsockname()[1]
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self.p/'good.pem',self.p/'good.key')
        def run():
            try:
                conn,_=listener.accept()
                with conn:
                    try:
                        with ctx.wrap_socket(conn,server_side=True): pass
                    except ssl.SSLError: pass
            finally: listener.close()
        thread=threading.Thread(target=run,daemon=True);thread.start()
        return port,thread
    def test_trusted_and_wrong_roots_real_handshake(self):
        for name,expect in [('good',True),('wrong',False)]:
            port,thread=self.start_server()
            root=(self.p/(name+'.pem')).read_text()
            if expect: self.assertTrue(check_tls(root,'localhost',port))
            else:
                with self.assertRaises(ssl.SSLCertVerificationError): check_tls(root,'localhost',port)
            thread.join(5);self.assertFalse(thread.is_alive())
    def test_root_identification_requires_system_trust_and_two_handshakes(self):
        def serve():
            listener=socket.socket(); listener.bind(('127.0.0.1',0)); listener.listen(2)
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(self.p/'good.pem',self.p/'good.key')
            port=listener.getsockname()[1]
            def run():
                try:
                    for _ in range(2):
                        conn,_=listener.accept()
                        with conn:
                            try:
                                with ctx.wrap_socket(conn,server_side=True): pass
                            except ssl.SSLError: pass
                finally: listener.close()
            thread=threading.Thread(target=run,daemon=True);thread.start()
            return port,thread,listener
        port,thread,_=serve()
        good=(self.p/'good.pem').read_text()
        wrong=(self.p/'wrong.pem').read_text()
        found=verified_root(wrong+good,'localhost',port)
        self.assertEqual(ssl.PEM_cert_to_DER_cert(found),ssl.PEM_cert_to_DER_cert(good))
        thread.join(5);self.assertFalse(thread.is_alive())
        with self.assertRaises(ValueError): verified_root('', 'localhost', 1)

    def test_header_only_reads_ota_ca(self):
        root=(self.p/'good.pem').read_text()
        header='// #define SECRET_PASS "do-not-print"\nstatic const char ASTRA_ROOT_CA[] = R"PEM('+root+')PEM";\n'
        self.assertEqual(get_ota_ca(header).strip(),root.strip())
        self.assertNotIn('do-not-print',get_ota_ca(header))
        with self.assertRaises(ValueError): get_ota_ca('// '+header.replace('\n','\n// '))
        with self.assertRaises(ValueError): get_ota_ca(header+header)
        with self.assertRaises(ValueError): get_ota_ca('static const char ASTRA_ROOT_CA[] = R"PEM(no certificate)PEM";')

if __name__ == '__main__': unittest.main()

"""Optional Ubuntu Certbot helper checks; requires the installed urllib3 package."""
import importlib.util
from importlib.machinery import SourceFileLoader
import ssl
import sys
import unittest
from pathlib import Path

path = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / 'deploy/certbot-system-tls.py'
spec = importlib.util.spec_from_loader('certificate_tls', SourceFileLoader('certificate_tls', str(path)))
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class CertificateTLSTests(unittest.TestCase):
    def test_system_roots_hostname_and_chain_verification_remain_enabled(self):
        context = helper.system_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertGreater(context.cert_store_stats()['x509_ca'], 0)

    def test_rejects_disabled_verification_and_obsolete_tls(self):
        for mode in [ssl.CERT_NONE, ssl.CERT_OPTIONAL]:
            with self.assertRaises(ValueError):
                helper.system_context(cert_reqs=mode)
        with self.assertRaises(ValueError):
            helper.system_context(ssl_minimum_version=ssl.TLSVersion.TLSv1_1)
        with self.assertRaises(ValueError):
            helper.system_context(ssl_version=ssl.PROTOCOL_TLSv1_1)

    def test_respects_explicit_supported_version_bounds(self):
        context = helper.system_context(ssl_minimum_version=ssl.TLSVersion.TLSv1_2,
                                        ssl_maximum_version=ssl.TLSVersion.TLSv1_3)
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertEqual(context.maximum_version, ssl.TLSVersion.TLSv1_3)


if __name__ == '__main__':
    unittest.main(verbosity=2)

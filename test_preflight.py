import unittest
from tools.preflight import dns_supported, os_release

class PreflightTests(unittest.TestCase):
    def test_os(self):
        self.assertTrue(os_release('ID=ubuntu\nVERSION_ID="24.04"\n'))
        self.assertFalse(os_release('ID=ubuntu\nVERSION_ID="22.04"\n'))
        self.assertFalse(os_release('ID=debian\nVERSION_ID="24.04"\n'))
    def test_dns(self):
        for value in ("127.0.0.53", "127.0.0.54", "1.1.1.1", "2606:4700:4700::1111"):
            self.assertTrue(dns_supported("nameserver " + value))
        for value in ("127.0.0.1", "192.168.1.1", "10.0.0.1", "169.254.169.254", "::1", "ff02::1", "::ffff:1.1.1.1", "invalid"):
            self.assertFalse(dns_supported("nameserver " + value))
        self.assertFalse(dns_supported("# no resolver"))
        self.assertFalse(dns_supported("nameserver 1.1.1.1\nnameserver 10.0.0.1"))
if __name__ == "__main__":
    unittest.main()

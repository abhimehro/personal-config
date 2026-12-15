"""
Tests for the infuse-media-server.py script.
This module specifically tests the authentication handlers and related methods
in isolation without needing to spin up a full HTTP server instance.
"""

import importlib.util
import os
import sys
import unittest
from unittest.mock import MagicMock

# Add the script directory to sys.path so we can import it
script_dir = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__), "..", "media-streaming", "archive", "scripts"
    )
)
sys.path.insert(0, script_dir)

# Import the script module dynamically since it has hyphens in the name
spec = importlib.util.spec_from_file_location(
    "infuse_media_server", os.path.join(script_dir, "infuse-media-server.py")
)
infuse_media_server = importlib.util.module_from_spec(spec)
sys.modules["infuse_media_server"] = infuse_media_server
spec.loader.exec_module(infuse_media_server)


class TestMediaServerHandler(unittest.TestCase):
    def setUp(self):
        # Create an instance without calling __init__ to avoid setting up sockets/server
        self.handler = infuse_media_server.MediaServerHandler.__new__(
            infuse_media_server.MediaServerHandler
        )

        # Mock the underlying HTTP handler methods
        self.handler.send_response = MagicMock()
        self.handler.send_header = MagicMock()
        self.handler.end_headers = MagicMock()
        self.handler.wfile = MagicMock()

        # Rate-limit state is module-global; isolate each test from the others.
        with infuse_media_server.AUTH_LOCK:
            infuse_media_server.FAILED_AUTH_ATTEMPTS.clear()

    def tearDown(self):
        infuse_media_server.AUTH_USER = None
        infuse_media_server.AUTH_PASS = None
        infuse_media_server.EXPECTED_AUTH_TOKEN = None
        with infuse_media_server.AUTH_LOCK:
            infuse_media_server.FAILED_AUTH_ATTEMPTS.clear()

    def _enable_auth(self):
        infuse_media_server.AUTH_USER = "test_user"
        infuse_media_server.AUTH_PASS = "test_pass"
        infuse_media_server.EXPECTED_AUTH_TOKEN = "mock_token"

    def test_send_auth_request_returns_401_with_basic_auth_header(self):
        """
        Test that send_auth_request sends a 401 response with the correct
        WWW-Authenticate Basic header and a response body.
        """
        # Call the method under test
        self.handler.send_auth_request()

        # Verify 401 response is sent
        self.handler.send_response.assert_called_once_with(401)

        # Verify correct WWW-Authenticate header is set
        self.handler.send_header.assert_called_once_with(
            "WWW-Authenticate", 'Basic realm="Infuse Media Server"'
        )

        # Verify end_headers is called to close the header block
        self.handler.end_headers.assert_called_once()

        # Verify the body is written
        self.handler.wfile.write.assert_called_once_with(b"Authentication required")

    def test_check_auth_missing_split(self):
        """
        Test that an Authorization header without a space triggers the except block
        and results in a 401 response (ValueError from unpacking).
        """
        # Setup mock authentication globals
        infuse_media_server.AUTH_USER = "test_user"
        infuse_media_server.AUTH_PASS = "test_pass"
        infuse_media_server.EXPECTED_AUTH_TOKEN = "mock_token"

        # Setup request context
        self.handler.client_address = ("127.0.0.1", 12345)
        self.handler.headers = {"Authorization": "BasicInvalidFormatNoSpace"}

        # Method under test
        result = self.handler.check_auth()

        # Assertions
        self.assertFalse(result)
        self.handler.send_response.assert_called_with(401)
        self.handler.send_header.assert_called_with(
            "WWW-Authenticate", 'Basic realm="Infuse Media Server"'
        )

    def test_check_auth_handles_comparison_exception(self):
        """
        Test that an exception during token comparison is caught and results
        in a 401 response.
        """
        # Setup mock authentication globals
        infuse_media_server.AUTH_USER = "test_user"
        infuse_media_server.AUTH_PASS = "test_pass"
        infuse_media_server.EXPECTED_AUTH_TOKEN = "mock_token"

        # Setup request context
        self.handler.client_address = ("127.0.0.1", 12345)

        # Force an exception from the token comparison logic so we can verify
        # that check_auth catches it and responds with 401.
        from unittest.mock import patch

        self.handler.headers = {"Authorization": "Basic SomeToken"}

        # Patch the compare_digest used inside infuse_media_server so the mock
        # is scoped to this module under test.
        with patch(
            "infuse_media_server.secrets.compare_digest",
            side_effect=Exception("Mocked exception"),
        ):
            result = self.handler.check_auth()

        # Assertions
        self.assertFalse(result)
        self.handler.send_response.assert_called_with(401)
        self.handler.send_header.assert_called_with(
            "WWW-Authenticate", 'Basic realm="Infuse Media Server"'
        )

    def test_generate_directory_listing_root(self):
        """
        Test that generate_directory_listing produces correct HTML output,
        handles proper paths, and escapes file and directory names for the root path.
        """
        # Include files and directories with characters needing escaping like < > &
        files = [
            "video.mp4",
            "movie.MKV",
            "folder with <tag>/",
            "document & file.txt",
            "<script>alert(1)</script>.avi",
        ]

        html_root = self.handler.generate_directory_listing(files, "/")

        self.assertIn("<title>Media Library - /</title>", html_root)
        self.assertIn(
            '<h1><span aria-hidden="true">\U0001f4c1</span> Media Library: //</h1>',
            html_root,
        )
        self.assertNotIn(".. (Parent Directory)", html_root)

        # File checks with escaped characters
        self.assertIn(
            '<li><a href="/video.mp4" class="file video"><span aria-hidden="true">\U0001f3ac</span> video.mp4</a></li>',
            html_root,
        )
        self.assertIn(
            '<li><a href="/folder with &lt;tag&gt;/" class="file directory"><span aria-hidden="true">\U0001f4c1</span> folder with &lt;tag&gt;</a></li>',
            html_root,
        )
        self.assertIn(
            '<li><a href="/document &amp; file.txt" class="file video"><span aria-hidden="true">\U0001f4c4</span> document &amp; file.txt</a></li>',
            html_root,
        )
        self.assertIn(
            '<li><a href="/&lt;script&gt;alert(1)&lt;/script&gt;.avi" class="file video"><span aria-hidden="true">\U0001f3ac</span> &lt;script&gt;alert(1)&lt;/script&gt;.avi</a></li>',
            html_root,
        )

    def test_generate_directory_listing_empty(self):
        """
        Test that generate_directory_listing produces a fallback empty state
        list item when the directory contains no files.
        """
        html_empty = self.handler.generate_directory_listing([], "/empty_folder")
        self.assertIn(
            '<li class="empty-state"><span class="file" style="color: #666;"><em>Directory is empty. <span style="font-size: 0.9em;">Add media files to this folder.</span></em></span></li>',
            html_empty,
        )

    def test_generate_directory_listing_subdirectory(self):
        """
        Test that generate_directory_listing produces correct HTML output,
        handles proper paths, and escapes file and directory names for subdirectories.
        """
        files = [
            "video.mp4",
            "movie.MKV",
            "folder with <tag>/",
            "document & file.txt",
            "<script>alert(1)</script>.avi",
        ]

        current_path = "/Movies & TV/Action <Sci-Fi>"
        html_sub = self.handler.generate_directory_listing(files, current_path)

        self.assertIn(
            "Media Library - /Movies &amp; TV/Action &lt;Sci-Fi&gt;", html_sub
        )
        self.assertIn(".. (Parent Directory)", html_sub)

        # Check parent link (split takes off the last component)
        # Note: actually current_path does NOT get escaped before computing parent?
        # Let's check code: parent = "/".join(current_path.rstrip("/").split("/")[:-1]) -> "/Movies & TV"
        # safe_parent = html.escape(parent) -> "/Movies &amp; TV"
        self.assertIn(
            '<li><a href="//Movies &amp; TV" class="file directory"><span aria-hidden="true">',
            html_sub,
        )

        # Check files in subdirectory (href should append to the escaped base_path)
        self.assertIn(
            '<li><a href="//Movies &amp; TV/Action &lt;Sci-Fi&gt;/video.mp4" class="file video"><span aria-hidden="true">\U0001f3ac</span> video.mp4</a></li>',
            html_sub,
        )
        self.assertIn(
            '<li><a href="//Movies &amp; TV/Action &lt;Sci-Fi&gt;/folder with &lt;tag&gt;/" class="file directory"><span aria-hidden="true">\U0001f4c1</span> folder with &lt;tag&gt;</a></li>',
            html_sub,
        )

    def test_check_auth_ttl_cleanup_evicts_only_expired(self):
        """Expired failure records are evicted; records inside the window stay."""
        import time

        self._enable_auth()
        now = time.time()
        window = infuse_media_server.AUTH_LOCKOUT_WINDOW
        with infuse_media_server.AUTH_LOCK:
            infuse_media_server.FAILED_AUTH_ATTEMPTS["192.168.1.10"] = {
                "count": 2,
                "last_attempt": now - window - 15,
            }
            infuse_media_server.FAILED_AUTH_ATTEMPTS["192.168.1.20"] = {
                "count": 1,
                "last_attempt": now - 10,
            }

        self.handler.client_address = ("192.168.1.30", 12345)
        self.handler.headers = {"Authorization": "Basic mock_token"}

        self.assertTrue(self.handler.check_auth())
        with infuse_media_server.AUTH_LOCK:
            self.assertNotIn("192.168.1.10", infuse_media_server.FAILED_AUTH_ATTEMPTS)
            self.assertIn("192.168.1.20", infuse_media_server.FAILED_AUTH_ATTEMPTS)

    def test_check_auth_rate_limited_returns_429(self):
        """An IP at the failure limit inside the window gets 429 + Retry-After."""
        import time

        self._enable_auth()
        client_ip = "192.168.1.99"
        with infuse_media_server.AUTH_LOCK:
            infuse_media_server.FAILED_AUTH_ATTEMPTS[client_ip] = {
                "count": infuse_media_server.AUTH_FAILURE_LIMIT,
                "last_attempt": time.time() - 5,
            }

        self.handler.client_address = (client_ip, 12345)
        self.handler.headers = {"Authorization": "Basic mock_token"}

        self.assertFalse(self.handler.check_auth())
        self.handler.send_response.assert_called_with(429)
        self.handler.send_header.assert_called_with("Retry-After", "60")
        self.handler.wfile.write.assert_called_with(b"Too Many Requests")

    def test_check_auth_below_limit_is_not_rate_limited(self):
        """One failure below the limit still reaches credential checking."""
        import time

        self._enable_auth()
        client_ip = "192.168.1.98"
        with infuse_media_server.AUTH_LOCK:
            infuse_media_server.FAILED_AUTH_ATTEMPTS[client_ip] = {
                "count": infuse_media_server.AUTH_FAILURE_LIMIT - 1,
                "last_attempt": time.time() - 5,
            }

        self.handler.client_address = (client_ip, 12345)
        self.handler.headers = {"Authorization": "Basic mock_token"}

        self.assertTrue(self.handler.check_auth())
        with infuse_media_server.AUTH_LOCK:
            self.assertNotIn(client_ip, infuse_media_server.FAILED_AUTH_ATTEMPTS)

    def test_record_auth_failure_moves_ip_to_end(self):
        """Each failure moves the IP to the back so the front stays oldest."""
        self.handler._record_auth_failure("10.0.0.1", 100.0)
        self.handler._record_auth_failure("10.0.0.2", 101.0)
        self.handler._record_auth_failure("10.0.0.1", 102.0)

        with infuse_media_server.AUTH_LOCK:
            self.assertEqual(
                list(infuse_media_server.FAILED_AUTH_ATTEMPTS), ["10.0.0.2", "10.0.0.1"]
            )
            self.assertEqual(
                infuse_media_server.FAILED_AUTH_ATTEMPTS["10.0.0.1"],
                {"count": 2, "last_attempt": 102.0},
            )

    def test_record_auth_failure_restarts_expired_count(self):
        """A stale record not yet evicted restarts at 1, as the full scan did."""
        window = infuse_media_server.AUTH_LOCKOUT_WINDOW
        with infuse_media_server.AUTH_LOCK:
            infuse_media_server.FAILED_AUTH_ATTEMPTS["10.0.0.5"] = {
                "count": 4,
                "last_attempt": 100.0,
            }

        self.handler._record_auth_failure("10.0.0.5", 100.0 + window + 1)

        with infuse_media_server.AUTH_LOCK:
            self.assertEqual(
                infuse_media_server.FAILED_AUTH_ATTEMPTS["10.0.0.5"]["count"], 1
            )

    def test_record_auth_failure_thread_safety_exact_counts(self):
        """Concurrent failures never lose an increment: 10 IPs x 5 failures each."""
        import threading
        import time

        start = threading.Barrier(50)

        def worker(worker_id):
            start.wait()
            self.handler._record_auth_failure(f"10.0.0.{worker_id % 10}", time.time())

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        with infuse_media_server.AUTH_LOCK:
            attempts = dict(infuse_media_server.FAILED_AUTH_ATTEMPTS)
        self.assertEqual(len(attempts), 10)
        for ip, attempt in attempts.items():
            self.assertEqual(attempt["count"], 5, ip)


if __name__ == "__main__":
    unittest.main()

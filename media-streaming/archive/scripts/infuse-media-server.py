#!/usr/bin/env python3

import argparse
import base64
import collections
import html
import os
import secrets
import socketserver
import string
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler
from urllib.parse import unquote

# Global auth credentials
AUTH_USER = None
AUTH_PASS = None
EXPECTED_AUTH_TOKEN = None

# Rate limiting for auth failures
AUTH_FAILURE_LIMIT = 5  # failures allowed per client IP within the window
AUTH_LOCKOUT_WINDOW = 60  # seconds; also sent as Retry-After on HTTP 429
# Ordered by last failure (oldest first) so expired entries can be evicted
# from the front without scanning every IP; guarded by AUTH_LOCK because
# ThreadingTCPServer handles requests on worker threads. Re-entrant because
# check_auth holds it across the whole decision and _record_auth_failure
# takes it again when called on its own.
FAILED_AUTH_ATTEMPTS = collections.OrderedDict()
AUTH_LOCK = threading.RLock()

DIRECTORY_LISTING_HEADER_TEMPLATE = """
        <!DOCTYPE html>
        <html lang="en">
        <head>
            <meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>Media Library - {safe_path}</title>
            <style>
                body {{ font-family: Arial, sans-serif; margin: 5%; }}
                .skip-link {{ position: absolute; top: 0; left: 0; transform: translateY(-150%); background: #000; color: #fff; padding: 8px; z-index: 100; text-decoration: none; transition: transform 0.2s; }}
                .skip-link:focus, .skip-link:focus-visible {{ transform: translateY(0); }}
                nav ul {{ list-style-type: none; padding: 0; margin: 0; }}
                nav li {{ margin: 0; padding: 0; }}
                .file {{ display: block; padding: 10px; text-decoration: none; color: #333; }}
                .file:hover, .file:focus-visible {{ background: #f0f0f0; outline: 2px solid #0066cc; outline-offset: -2px; }}
                .directory {{ font-weight: bold; color: #0066cc; }}
                .video {{ color: #c04c00; }}
            </style>
        </head>
        <body>
            <a href="#main-content" class="skip-link">Skip to main content</a>
            <header>
                <h1><span aria-hidden="true">📁</span> Media Library: /{safe_path}</h1>
            </header>
            <main id="main-content">
                <nav aria-label="Directory listing">
                    <ul>
"""

DIRECTORY_LISTING_FOOTER = """
                </ul>
            </nav>
            </main>
        </body>
        </html>
"""


class MediaServerHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        self.rclone_remote = "media:"
        super().__init__(*args, **kwargs)

    def do_HEAD(self):
        if not self.check_auth():
            return
        super().do_HEAD()

    def check_auth(self):

        if not AUTH_USER or not AUTH_PASS:
            return True

        # Extract client IP
        client_ip = self.client_address[0]

        # The limit check, credential comparison and failure recording are one
        # critical section, so a burst of parallel requests from one IP cannot
        # all pass the check before any failure is recorded. The comparison is
        # in-memory and constant-time; all HTTP writes happen after the lock is
        # released. The clock is also sampled under the lock so recorded
        # timestamps always agree with the dict order that front-eviction needs.
        with AUTH_LOCK:
            now = time.time()
            self._cleanup_expired_failed_attempts(now)
            if self._is_rate_limited(client_ip, now):
                outcome = "limited"
            elif self._credentials_valid():
                # Successful auth resets the counter safely
                FAILED_AUTH_ATTEMPTS.pop(client_ip, None)
                outcome = "ok"
            else:
                self._record_auth_failure(client_ip, now)
                outcome = "denied"

        if outcome == "limited":
            self.send_response(429)
            self.send_header("Retry-After", str(AUTH_LOCKOUT_WINDOW))
            self.end_headers()
            self.wfile.write(b"Too Many Requests")
            return False

        if outcome == "denied":
            self.send_auth_request()
            return False

        return True

    def _credentials_valid(self):
        """Return True if the request carries the expected Basic credentials."""
        auth_header = self.headers.get("Authorization")
        if not auth_header:
            return False

        try:
            auth_type, auth_data = auth_header.split(" ", 1)
            if auth_type.lower() != "basic":
                return False

            # ⚡ Performance: Compare base64 token directly to avoid decoding and splitting overhead
            return bool(secrets.compare_digest(auth_data, EXPECTED_AUTH_TOKEN))
        except Exception:
            return False

    @staticmethod
    def _cleanup_expired_failed_attempts(now):
        """Evict expired failure records from the front of the ordered dict.

        Entries are kept in last-failure order, so the loop stops at the first
        record still inside the lockout window. Caller must hold AUTH_LOCK.
        """
        while FAILED_AUTH_ATTEMPTS:
            oldest = next(iter(FAILED_AUTH_ATTEMPTS.values()))
            if now - oldest["last_attempt"] <= AUTH_LOCKOUT_WINDOW:
                break
            FAILED_AUTH_ATTEMPTS.popitem(last=False)

    @staticmethod
    def _is_rate_limited(ip, now):
        """Return True if ip hit the failure limit within the window.

        Caller must hold AUTH_LOCK.
        """
        attempts = FAILED_AUTH_ATTEMPTS.get(ip)
        return bool(
            attempts
            and attempts["count"] >= AUTH_FAILURE_LIMIT
            and now - attempts["last_attempt"] < AUTH_LOCKOUT_WINDOW
        )

    def _record_auth_failure(self, ip, now):
        """Helper to record failed auth attempts for rate limiting."""
        with AUTH_LOCK:
            attempt = FAILED_AUTH_ATTEMPTS.get(ip)
            # An expired record that early-exit cleanup has not reached yet
            # restarts the count, matching the old full-scan behaviour.
            if attempt is None or now - attempt["last_attempt"] > AUTH_LOCKOUT_WINDOW:
                attempt = {"count": 0, "last_attempt": now}
                FAILED_AUTH_ATTEMPTS[ip] = attempt
            attempt["count"] += 1
            attempt["last_attempt"] = now
            FAILED_AUTH_ATTEMPTS.move_to_end(ip)

    def send_auth_request(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Infuse Media Server"')
        self.end_headers()
        self.wfile.write(b"Authentication required")

    def validate_path(self, path):
        """
        Validates the path to prevent directory traversal and argument injection.
        Returns the validated path or raises ValueError.
        """
        # Decode URL encoding (already done by caller, but good to be safe if moved)
        # unquote(path) is called before passing here in do_GET

        # Normalize backslashes to forward slashes to prevent bypasses
        clean_path = path.replace("\\", "/")

        # Remove leading slash to ensure relative path
        clean_path = clean_path.lstrip("/")
        # 1. Prevent Directory Traversal
        # Check for '..' components
        parts = clean_path.split("/")
        if ".." in parts:
            raise ValueError("Invalid path: Directory traversal attempt detected")

        # 2. Prevent Argument Injection (for rclone)
        # Check if path starts with '-'
        if clean_path.startswith("-"):
            raise ValueError("Invalid path: Argument injection attempt detected")

        # 3. Prevent Null Byte Injection
        if "\0" in clean_path:
            raise ValueError("Invalid path: Null byte detected")

        return clean_path

    def do_GET(self):
        """Handle GET requests by proxying to rclone."""
        if not self.check_auth():
            return

        try:
            # unquote first, then validate (which does lstrip)
            raw_path = unquote(self.path)
            path = self.validate_path(raw_path)
        except ValueError as e:
            self.send_error(403, str(e))
            return

        try:
            if path == "":
                # List root directory
                result = subprocess.run(
                    ["rclone", "lsf", self.rclone_remote],
                    capture_output=True,
                    text=True,
                )
                if result.returncode == 0:
                    content = self.generate_directory_listing(
                        result.stdout.strip().split("\n"), "/"
                    )
                    self.send_directory_response(content)
                else:
                    self.send_error(500, "Failed to list directory")
            else:
                # Check if it's a directory
                result = subprocess.run(
                    ["rclone", "lsf", f"{self.rclone_remote}{path}/"],
                    capture_output=True,
                    text=True,
                )
                if result.returncode == 0:
                    # It's a directory
                    files = (
                        result.stdout.strip().split("\n")
                        if result.stdout.strip()
                        else []
                    )
                    content = self.generate_directory_listing(files, path)
                    self.send_directory_response(content)
                else:
                    # Try as a file
                    self.stream_file(path)
        except Exception as e:
            print(f"Error: {e}")
            self.send_error(500, str(e))

    def stream_file(self, path):
        """Stream a file from rclone."""
        try:
            # Start rclone cat process
            process = subprocess.Popen(
                ["rclone", "cat", f"{self.rclone_remote}{path}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            # Send headers
            self.send_response(200)
            self.send_header("Content-Type", self.guess_type(path))
            self.send_header("Accept-Ranges", "bytes")
            # Security Headers for file content
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()

            # Stream the file
            while True:
                # ⚡ Performance: Read 64KB chunks (up from 8KB) for better throughput
                chunk = process.stdout.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)

            process.wait()
        except Exception as e:
            # Cannot send error header after response started
            print(f"Failed to stream file: {e}")

    def generate_directory_listing(self, files, current_path):
        """Generate HTML directory listing."""
        safe_path = html.escape(current_path)

        html_parts = [DIRECTORY_LISTING_HEADER_TEMPLATE.format(safe_path=safe_path)]

        # Add parent directory link if not root
        if current_path and current_path != "/":
            parent = "/".join(current_path.rstrip("/").split("/")[:-1])
            # Parent path is constructed safely from split, but escaping is good hygiene
            safe_parent = html.escape(parent)
            html_parts.append(
                f'<li><a href="/{safe_parent}" class="file directory"><span aria-hidden="true">\U0001f4c1</span> .. (Parent Directory)</a></li>\n'
            )

        # ⚡ Performance: tuple for fast C-level endswith checking
        video_exts = (".mp4", ".mkv", ".avi", ".mov")
        video_icon = "\U0001f3ac"
        file_icon = "\U0001f4c4"

        # Add files and directories
        # ⚡ Performance: Use generator expression/list comprehension instead of for loop with .append
        # Pre-compute the base path logic to avoid evaluating it per-item
        # Pre-escape the base path once to avoid O(N) redundant string concatenations and html.escape calls
        # This reduces overhead for large directories
        base_path = f"{current_path.rstrip('/')}/" if current_path != "/" else ""
        safe_base_path = html.escape(base_path)

        items_html = [
            (
                (
                    f'<li><a href="/{safe_base_path}{html.escape(item)}" class="file directory">'
                    f'<span aria-hidden="true">\U0001f4c1</span> {html.escape(item)[:-1]}</a></li>\n'
                )
                if item.endswith("/")
                else (
                    f'<li><a href="/{safe_base_path}{html.escape(item)}" class="file video">'
                    f'<span aria-hidden="true">{video_icon if item.lower().endswith(video_exts) else file_icon}</span> {html.escape(item)}</a></li>\n'
                )
            )
            for item in files
            if item
        ]
        if not items_html:
            items_html.append(
                '<li class="empty-state"><span class="file" style="color: #666;" role="status"><em>Directory is empty. <span style="font-size: 0.9em;">Add media files to this folder.</span></em></span></li>\n'
            )
        html_parts.extend(items_html)

        html_parts.append(DIRECTORY_LISTING_FOOTER)
        return "".join(html_parts)

    def send_directory_response(self, content):
        """Send directory listing response."""
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content.encode("utf-8"))))
        # Security Headers
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'unsafe-inline'; script-src 'none';",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(content.encode("utf-8"))


def _get_or_generate_user(args):
    user = args.user or os.environ.get("AUTH_USER")
    if user:
        return user, False
    user_alphabet = string.ascii_lowercase + string.digits
    return "user_" + "".join(secrets.SystemRandom().choices(user_alphabet, k=8)), True


def _get_or_prompt_password(args, user, generated_user):
    password = args.password or os.environ.get("AUTH_PASS")
    if password:
        print(
            "\n🔒 Security: Authentication Enabled (using configured credentials; password is hidden)\n"
        )
        return password

    if not sys.stdout.isatty():
        print(
            "\n❌ Error: Interactive password entry is not supported when output is not a TTY.",
            file=sys.stderr,
        )
        print(
            "   (e.g., when output is redirected to a file or running in automation/CI)",
            file=sys.stderr,
        )
        print(
            "Please provide a password using the --password argument or the AUTH_PASS environment variable.",
            file=sys.stderr,
        )
        sys.exit(1)

    import getpass

    print("\n🔒 Security: Authentication Enabled")
    print(f"   User: {user}")
    if generated_user:
        print("   (Random username generated. Set custom user via --user)")

    while not password:
        try:
            password = getpass.getpass("   Enter password for Basic Auth: ")
        except (EOFError, KeyboardInterrupt):
            print(
                "\n❌ Error: Password entry aborted. Cannot start server without a password.",
                file=sys.stderr,
            )
            sys.exit(1)
        if not password:
            print("   Password cannot be empty. Please try again.")
    print("   Password set securely.\n")
    return password


def setup_authentication(args):
    """Set up authentication credentials with secure defaults.

    Returns: tuple (AUTH_USER, AUTH_PASS, EXPECTED_AUTH_TOKEN) or exits if password cannot be generated.
    """
    user, generated_user = _get_or_generate_user(args)
    password = _get_or_prompt_password(args, user, generated_user)

    expected_token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode(
        "utf-8"
    )
    return user, password, expected_token


def verify_rclone_remote():
    """Verify that rclone media remote exists.

    Exits if the remote is not found.
    """
    result = subprocess.run(["rclone", "listremotes"], capture_output=True, text=True)
    if "media:" not in result.stdout:
        print("❌ Error: 'media:' remote not found in rclone")
        print("Available remotes:")
        print(result.stdout)
        sys.exit(1)


def main():
    """Start the Infuse-compatible media server."""
    parser = argparse.ArgumentParser(description="Infuse Media Server")
    parser.add_argument(
        "port", type=int, nargs="?", default=8080, help="Port to serve on"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host interface to bind to")
    parser.add_argument(
        "--public", action="store_true", help="Bind to all interfaces (0.0.0.0)"
    )
    parser.add_argument("--user", help="Username for Basic Auth")
    parser.add_argument("--password", help="Password for Basic Auth")
    args = parser.parse_args()

    global AUTH_USER, AUTH_PASS, EXPECTED_AUTH_TOKEN

    # Verify rclone setup
    verify_rclone_remote()

    # Configure authentication
    AUTH_USER, AUTH_PASS, EXPECTED_AUTH_TOKEN = setup_authentication(args)

    # Configure host
    host = "0.0.0.0" if args.public else args.host

    print(f"🚀 Starting Infuse-Compatible Media Server on http://{host}:{args.port}")
    if args.public:
        print("⚠️  Public Access Enabled (0.0.0.0). Ensure your network is trusted.")

    try:
        # ⚡ Performance: Use ThreadingTCPServer to handle concurrent requests (e.g. streaming + browsing)
        with socketserver.ThreadingTCPServer(
            (host, args.port), MediaServerHandler
        ) as httpd:
            print("Press Ctrl+C to stop")
            httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n🛑 Server stopped")


if __name__ == "__main__":
    main()

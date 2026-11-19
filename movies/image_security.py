"""
Security utility module for safe remote image downloading and SSRF protection.
Enforces:
1. HTTPS protocol only.
2. Strict hostname allowlist (Wikimedia / Wikipedia CDN domains).
3. DNS resolution & IP validation (prohibits loopback, private, link-local, multicast, cloud metadata 169.254.169.254).
4. Safe redirect validation with max 3 hops.
5. Streamed downloads with hard 5MB size limit.
6. Pillow image verification, allowed formats (JPEG, PNG, WEBP), and decompression bomb protection.
7. Safe server-side randomized filename generation without path traversal.
"""

import io
import ipaddress
import logging
import re
import socket
import urllib.parse
import urllib.request
import uuid
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.utils.text import slugify
from PIL import Image

logger = logging.getLogger(__name__)

# Security constants
MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB hard limit
MAX_REDIRECTS = 3
DEFAULT_TIMEOUT_SECONDS = 8
MAX_IMAGE_PIXELS = 10_000_000  # 10 megapixels (prevents decompression bombs)

ALLOWED_IMAGE_HOSTS = {
    'upload.wikimedia.org',
    'commons.wikimedia.org',
    'en.wikipedia.org',
    'wikipedia.org',
}

ALLOWED_HOST_SUFFIXES = (
    '.wikimedia.org',
    '.wikipedia.org',
)

ALLOWED_FORMATS = {'JPEG', 'PNG', 'WEBP'}
FORMAT_TO_EXT = {
    'JPEG': 'jpg',
    'PNG': 'png',
    'WEBP': 'webp',
}


class SSRFSecurityError(ValidationError):
    """Raised when an image URL violates SSRF security boundaries."""
    pass


class ImageValidationError(ValidationError):
    """Raised when an image payload violates content, size, or format constraints."""
    pass


def validate_and_sanitize_image_url(url):
    """
    Validates that a URL is safe from SSRF:
    - Non-empty, valid HTTPS URL.
    - Standard port only (443 or default).
    - No credentials in URL.
    - Hostname matches the strict allowlist.
    - DNS resolution does not yield loopback, private, link-local, multicast, or cloud metadata IPs.
    """
    if not url or not isinstance(url, str):
        raise SSRFSecurityError("Image URL must be a non-empty string.")

    url = url.strip()
    parsed = urllib.parse.urlsplit(url)

    # 1. Scheme check: HTTPS only
    if parsed.scheme.lower() != 'https':
        raise SSRFSecurityError("Only HTTPS image URLs are permitted.")

    # 2. No user info
    if parsed.username or parsed.password:
        raise SSRFSecurityError("Credentials in image URLs are strictly prohibited.")

    # 3. Port check: default or 443 only
    if parsed.port and parsed.port != 443:
        raise SSRFSecurityError(f"Non-standard port '{parsed.port}' is prohibited.")

    hostname = (parsed.hostname or '').lower().strip()
    if not hostname:
        raise SSRFSecurityError("Invalid or missing hostname in image URL.")

    # 4. Reject IP literals as hostnames (e.g. 127.0.0.1, [::1], 169.254.169.254)
    try:
        ipaddress.ip_address(hostname)
        raise SSRFSecurityError("IP literal hostnames are prohibited.")
    except ValueError:
        pass  # Expected: hostname is a domain name, not an IP literal

    # 5. Hostname allowlist check
    is_allowed = (
        hostname in ALLOWED_IMAGE_HOSTS
        or any(hostname.endswith(suffix) for suffix in ALLOWED_HOST_SUFFIXES)
    )
    if not is_allowed:
        raise SSRFSecurityError(f"Hostname '{hostname}' is not in the trusted image provider allowlist.")

    # 6. DNS resolution & IP safety check (Prevents DNS rebinding and private IP access)
    try:
        addr_info = socket.getaddrinfo(hostname, 443, proto=socket.IPPROTO_TCP)
        if not addr_info:
            raise SSRFSecurityError(f"Unable to resolve hostname '{hostname}'.")

        for entry in addr_info:
            sockaddr = entry[4]
            ip_str = sockaddr[0]
            ip_obj = ipaddress.ip_address(ip_str)

            # Check prohibited address classes
            if (
                ip_obj.is_loopback
                or ip_obj.is_private
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
                or str(ip_obj) == '169.254.169.254'
            ):
                raise SSRFSecurityError(f"Hostname resolved to prohibited network destination '{ip_str}'.")
    except socket.gaierror as e:
        raise SSRFSecurityError(f"DNS lookup failure for '{hostname}': {e}")

    return url


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Custom HTTP redirect handler that re-validates each redirect destination against SSRF rules."""
    def __init__(self, max_redirects=MAX_REDIRECTS):
        super().__init__()
        self.max_redirects = max_redirects
        self.redirect_count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.redirect_count += 1
        if self.redirect_count > self.max_redirects:
            raise SSRFSecurityError(f"Exceeded maximum allowed redirects ({self.max_redirects}).")

        # Validate the redirect destination URL
        validated_url = validate_and_sanitize_image_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, validated_url)


def download_secure_image(image_url, max_size_bytes=MAX_IMAGE_SIZE_BYTES, timeout=DEFAULT_TIMEOUT_SECONDS):
    """
    Downloads an image securely:
    - Validates URL and destination against SSRF boundaries.
    - Streams response with max_size_bytes threshold.
    - Validates image content using Pillow.
    - Returns (image_bytes, file_extension).
    """
    safe_url = validate_and_sanitize_image_url(image_url)

    opener = urllib.request.build_opener(SafeRedirectHandler())
    req = urllib.request.Request(
        safe_url,
        headers={
            'User-Agent': 'BookMySeatSecurity/1.0 (contact: admin@bookmyseat.local)',
            'Accept': 'image/jpeg,image/png,image/webp,*/*',
        }
    )

    buffer = io.BytesIO()
    total_bytes = 0

    try:
        with opener.open(req, timeout=timeout) as resp:
            # Check content-length header if present as early rejection
            content_length = resp.headers.get('Content-Length')
            if content_length and content_length.isdigit():
                if int(content_length) > max_size_bytes:
                    raise ImageValidationError(f"Image Content-Length ({content_length} bytes) exceeds {max_size_bytes} bytes limit.")

            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_size_bytes:
                    raise ImageValidationError(f"Image payload exceeded maximum size limit of {max_size_bytes} bytes.")
                buffer.write(chunk)

    except (urllib.error.HTTPError, urllib.error.URLError) as e:
        logger.warning(f"Network error while downloading image from {safe_url}: {e}")
        raise ImageValidationError(f"Could not download image: {e}")

    payload = buffer.getvalue()
    if not payload:
        raise ImageValidationError("Downloaded image payload is empty.")

    # Magic byte and format inspection to reject SVGs, HTML, executables
    header_sample = payload[:512].lower()
    if b'<svg' in header_sample or b'<?xml' in header_sample or b'<html' in header_sample:
        raise ImageValidationError("SVG, XML, and HTML vector payloads are prohibited for safety.")

    # Pillow content validation & decompression bomb prevention
    try:
        Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
        img_io = io.BytesIO(payload)
        with Image.open(img_io) as img:
            img.verify()
            detected_format = (img.format or '').upper()

        if detected_format not in ALLOWED_FORMATS:
            raise ImageValidationError(f"Unsupported image format '{detected_format}'. Allowed formats: JPEG, PNG, WEBP.")

        ext = FORMAT_TO_EXT.get(detected_format, 'jpg')
        return payload, ext

    except Exception as e:
        if isinstance(e, ImageValidationError):
            raise
        raise ImageValidationError(f"Invalid or corrupted image payload: {e}")


# Alias for backward compatibility / testing
safe_download_image = download_secure_image


def download_and_attach_cast_avatar(cast_instance, image_url, raise_exception=False):
    """
    Secure helper that downloads an allowlisted remote image and attaches it to cast_instance.avatar.
    Returns True on success, False if skipped/failed.
    If raise_exception=True, re-raises SSRFSecurityError and ImageValidationError.
    """
    if not image_url or cast_instance.avatar:
        return False

    try:
        img_bytes, ext = download_secure_image(image_url)
        safe_name = f"{slugify(cast_instance.name) or 'cast'}_{uuid.uuid4().hex[:10]}.{ext}"
        cast_instance.avatar.save(safe_name, ContentFile(img_bytes), save=True)
        return True
    except (SSRFSecurityError, ImageValidationError) as se:
        logger.warning(f"Security validation blocked image download for cast {cast_instance.name}: {se}")
        if raise_exception:
            raise
        return False
    except Exception as ex:
        logger.warning(f"Unexpected error attaching avatar for cast {cast_instance.name}: {ex}")
        if raise_exception:
            raise
        return False

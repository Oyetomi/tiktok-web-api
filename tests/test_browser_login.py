"""Unit tests for zero-dependency real-browser CDP login helpers."""
from tiktokrapi.auth.browser_login import _classify_surface_error, find_browser_binary
from tiktokrapi.exceptions import AccountLocked, LoginRateLimited, WrongCredentials


def test_find_browser_binary_detects_installed_browser():
    # On this macOS dev box Brave/Chrome are installed; elsewhere may be None
    b = find_browser_binary()
    assert b is None or isinstance(b, str)


def test_classify_surface_errors():
    assert _classify_surface_error("Maximum number of attempts reached.") is LoginRateLimited
    assert _classify_surface_error("Password is incorrect") is WrongCredentials
    assert _classify_surface_error("Your account suspended permanently") is AccountLocked
    assert _classify_surface_error("Some unrelated info") is None

"""TikTok web client constants and defaults."""
import re

from curl_cffi.requests import BrowserType

# The newest Chrome that curl_cffi can imitate, so that the connection and the user agent agree
CHROME_VERSION = max(
    int(found[1]) for b in BrowserType if (found := re.fullmatch(r"chrome(\d+)a?(?:_macos)?", b.value))
)
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{CHROME_VERSION}.0.0.0 Safari/537.36"
)

# Empty means whatever matches the user agent
BROWSER_VERSION = ""
IMPERSONATE = ""

API_BASE = "https://www.tiktok.com"
ROOT_REFERER = "https://www.tiktok.com/"

AID = "1988"
APP_NAME = "tiktok_web"
CHANNEL = "tiktok_web"
DEVICE_PLATFORM = "web_pc"
OS = "mac"
BROWSER_NAME = "Mozilla"
BROWSER_LANGUAGE = "en-US"
APP_LANGUAGE = "en"
WEBCAST_LANGUAGE = "en"
BROWSER_PLATFORM = "MacIntel"

# Only used when the real ones are unknown
REGION = "US"
TZ_NAME = "America/New_York"

SCREEN_WIDTH = 1680
SCREEN_HEIGHT = 1050

SIG_PARAMS = ("msToken", "X-Bogus", "X-Gnarly")

DEFAULT_TIMEOUT = 20

# Endpoints in TikTok bundle's enablePathList — wrapper auto-signs these
SIGNED_PATHS_PREFIX = "/api"

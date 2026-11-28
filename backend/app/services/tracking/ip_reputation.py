"""Live ASN and IP reputation lookup with in-memory TTL caching and fail-open timeout."""

from dataclasses import dataclass
import ipaddress
import time

import httpx

from app.config import settings

# Known email security gateway / scanner ASN organization keywords
SECURITY_VENDOR_ORG_KEYWORDS = (
    "mimecast",
    "proofpoint",
    "barracuda",
    "zscaler",
    "forcepoint",
    "sophos",
    "trend micro",
    "symantec",
    "messagelabs",
    "fireeye",
    "palo alto",
    "fortinet",
    "hornetsecurity",
    "ironport",
)

# Known cloud/hosting ASN organization keywords (fallback when ip-api hosting flag is false)
HOSTING_ORG_KEYWORDS = (
    "amazon",
    "aws",
    "microsoft",
    "azure",
    "google cloud",
    "digitalocean",
    "hetzner",
    "ovh",
    "linode",
    "akamai",
    "vultr",
    "oracle",
    "alibaba",
    "scaleway",
    "upcloud",
    "contabo",
    "choopa",
)


@dataclass(frozen=True, slots=True)
class IPReputationResult:
    """Reputation metadata for a public IP address."""

    ip_address: str
    is_hosting: bool
    is_proxy: bool = False
    is_security_vendor: bool = False
    asn: str | None = None
    org: str | None = None
    isp: str | None = None
    source: str = "ip-api"


def _is_public_ip(ip_str: str | None) -> bool:
    if not ip_str:
        return False
    try:
        ip = ipaddress.ip_address(ip_str.strip())
        return not (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        )
    except ValueError:
        return False


def _detect_org_flags(org: str | None, isp: str | None, asn: str | None) -> tuple[bool, bool]:
    """Returns (is_security_vendor, is_hosting_keyword) from ASN/org strings."""
    combined = " ".join(part for part in (org, isp, asn) if part).lower()
    if not combined:
        return False, False
    is_sec = any(kw in combined for kw in SECURITY_VENDOR_ORG_KEYWORDS)
    is_host = any(kw in combined for kw in HOSTING_ORG_KEYWORDS)
    return is_sec, is_host


class IPReputationService:
    """Queries live ASN/IP reputation via ip-api.com with TTL caching and fail-open safety."""

    CACHE_TTL_SECONDS = 86400.0  # 24 hours
    MAX_CACHE_SIZE = 4096

    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, IPReputationResult]] = {}

    def _get_cached(self, ip: str) -> IPReputationResult | None:
        entry = self._cache.get(ip)
        if not entry:
            return None
        expires_at, result = entry
        if time.monotonic() > expires_at:
            self._cache.pop(ip, None)
            return None
        return result

    def _set_cached(self, ip: str, result: IPReputationResult) -> None:
        if len(self._cache) >= self.MAX_CACHE_SIZE:
            # Evict oldest inserted entry
            oldest_key = next(iter(self._cache))
            self._cache.pop(oldest_key, None)
        self._cache[ip] = (time.monotonic() + self.CACHE_TTL_SECONDS, result)

    def clear_cache(self) -> None:
        self._cache.clear()

    async def lookup(self, ip_address: str | None) -> IPReputationResult | None:
        """
        Looks up ASN/hosting reputation for a public IP address.
        Returns None on private/invalid IPs, disabled config, or network/timeout errors (fail-open).
        """
        if not settings.ip_reputation_enabled:
            return None

        if not _is_public_ip(ip_address):
            return None

        clean_ip = ip_address.strip()  # type: ignore[union-attr]
        cached = self._get_cached(clean_ip)
        if cached is not None:
            return cached

        timeout_sec = max(settings.ip_reputation_timeout_ms, 100) / 1000.0
        url = f"http://ip-api.com/json/{clean_ip}?fields=status,isp,org,as,hosting,proxy"

        try:
            async with httpx.AsyncClient(timeout=timeout_sec) as client:
                resp = await client.get(url)
                if resp.status_code != 200:
                    return None
                data = resp.json()
        except Exception:
            # Fail-open: never block pixel or click tracking on external API failure
            return None

        if data.get("status") != "success":
            return None

        org = data.get("org") or None
        isp = data.get("isp") or None
        asn = data.get("as") or None
        is_sec, is_host_kw = _detect_org_flags(org, isp, asn)
        is_hosting = bool(data.get("hosting")) or is_host_kw
        is_proxy = bool(data.get("proxy"))

        result = IPReputationResult(
            ip_address=clean_ip,
            is_hosting=is_hosting,
            is_proxy=is_proxy,
            is_security_vendor=is_sec,
            asn=asn,
            org=org,
            isp=isp,
            source="ip-api",
        )
        self._set_cached(clean_ip, result)
        return result


ip_reputation_service = IPReputationService()

"""Bot, Scanner, and Prefetch Event Classifier for open and click tracking.
Complies with PRD Section 23: Bot/Prefetch Classification.
"""

from datetime import UTC, datetime
import ipaddress

from app.services.tracking.ip_reputation import IPReputationResult

# Known image proxy user agent signatures
IMAGE_PROXY_SIGNATURES = [
    "googleimageproxy",
    "yahoo! slurp",
    "yahoocache",
    "apple mail privacy protection",
    "apple-mpp",
    "cloudflare-always-online",
]

# Automated enterprise security scanner and email security gateway signatures
SECURITY_SCANNER_SIGNATURES = [
    "barracuda",
    "mimecast",
    "proofpoint",
    "trend micro",
    "symantec",
    "virustotal",
    "zscaler",
    "cisco",
    "sophos",
    "fireeye",
    "palo alto",
    "paloalto",
    "fortinet",
    "spamassassin",
    "mailguard",
    "forcepoint",
    "hornetsecurity",
    "mcafee",
    "kaspersky",
    "avast",
    "eset",
    "cyren",
    "safelinks",
    "bingpreview",
]

# Automated HTTP clients, crawlers, and headless browser signatures
AUTOMATION_SIGNATURES = [
    "bot",
    "spider",
    "crawler",
    "headless",
    "phantomjs",
    "puppeteer",
    "playwright",
    "selenium",
    "python-requests",
    "aiohttp",
    "httpx",
    "curl",
    "wget",
    "go-http-client",
    "apache-httpclient",
    "okhttp",
    "java/",
    "winhttp",
    "urllib",
    "libwww",
    "scrapy",
    "node-fetch",
    "axios",
    "postman",
]

# Known CIDR blocks for cloud email image proxies
GOOGLE_PROXY_NETWORKS = [
    ipaddress.ip_network("66.249.64.0/19"),
    ipaddress.ip_network("72.14.192.0/18"),
    ipaddress.ip_network("209.85.128.0/17"),
]

# Known CIDR blocks for Microsoft Defender / Exchange Online scanners
MICROSOFT_SCANNER_NETWORKS = [
    ipaddress.ip_network("40.76.0.0/14"),
    ipaddress.ip_network("40.92.0.0/15"),
    ipaddress.ip_network("40.107.0.0/16"),
    ipaddress.ip_network("52.100.0.0/14"),
]

# Known CIDR blocks for major cloud/hosting providers (AWS, Azure, GCP, OVH, Hetzner)
DATACENTER_NETWORKS: list[tuple[str, ipaddress.IPv4Network]] = [
    # AWS (representative major EC2/CloudFront blocks)
    ("AWS", ipaddress.ip_network("3.0.0.0/9")),
    ("AWS", ipaddress.ip_network("13.32.0.0/11")),
    ("AWS", ipaddress.ip_network("18.128.0.0/9")),
    ("AWS", ipaddress.ip_network("34.192.0.0/10")),
    ("AWS", ipaddress.ip_network("35.152.0.0/13")),
    ("AWS", ipaddress.ip_network("52.0.0.0/10")),
    ("AWS", ipaddress.ip_network("54.64.0.0/10")),
    ("AWS", ipaddress.ip_network("54.144.0.0/12")),
    # Azure (non-scanner general cloud blocks)
    ("Azure", ipaddress.ip_network("13.64.0.0/11")),
    ("Azure", ipaddress.ip_network("20.0.0.0/11")),
    ("Azure", ipaddress.ip_network("20.32.0.0/11")),
    ("Azure", ipaddress.ip_network("20.64.0.0/10")),
    ("Azure", ipaddress.ip_network("51.104.0.0/13")),
    # GCP
    ("GCP", ipaddress.ip_network("34.64.0.0/10")),
    ("GCP", ipaddress.ip_network("35.184.0.0/13")),
    ("GCP", ipaddress.ip_network("35.192.0.0/12")),
    ("GCP", ipaddress.ip_network("35.208.0.0/12")),
    ("GCP", ipaddress.ip_network("35.224.0.0/12")),
    # OVH
    ("OVH", ipaddress.ip_network("51.38.0.0/16")),
    ("OVH", ipaddress.ip_network("51.68.0.0/16")),
    ("OVH", ipaddress.ip_network("51.75.0.0/16")),
    ("OVH", ipaddress.ip_network("51.83.0.0/16")),
    ("OVH", ipaddress.ip_network("51.91.0.0/16")),
    ("OVH", ipaddress.ip_network("54.36.0.0/14")),
    ("OVH", ipaddress.ip_network("137.74.0.0/16")),
    ("OVH", ipaddress.ip_network("145.239.0.0/16")),
    # Hetzner
    ("Hetzner", ipaddress.ip_network("5.9.0.0/16")),
    ("Hetzner", ipaddress.ip_network("78.46.0.0/15")),
    ("Hetzner", ipaddress.ip_network("88.198.0.0/16")),
    ("Hetzner", ipaddress.ip_network("95.216.0.0/15")),
    ("Hetzner", ipaddress.ip_network("116.202.0.0/15")),
    ("Hetzner", ipaddress.ip_network("135.181.0.0/16")),
    ("Hetzner", ipaddress.ip_network("138.201.0.0/16")),
    ("Hetzner", ipaddress.ip_network("148.251.0.0/16")),
    ("Hetzner", ipaddress.ip_network("159.69.0.0/16")),
    ("Hetzner", ipaddress.ip_network("168.119.0.0/16")),
]


def _match_network(ip_str: str | None, networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network]) -> bool:
    if not ip_str:
        return False
    try:
        ip = ipaddress.ip_address(ip_str.strip())
        return any(ip in net for net in networks)
    except ValueError:
        return False


def _match_datacenter_ip(ip_str: str | None) -> str | None:
    """Returns cloud/hosting provider name if IP belongs to a known datacenter CIDR."""
    if not ip_str:
        return None
    try:
        ip = ipaddress.ip_address(ip_str.strip())
        if ip.version != 4:
            return None
        for provider, net in DATACENTER_NETWORKS:
            if ip in net:
                return provider
        return None
    except ValueError:
        return None


class EventClassifier:
    """Classifies tracking requests into human vs proxy/scanner categories."""

    @staticmethod
    def classify_open(
        sent_at: datetime | None,
        occurred_at: datetime,
        user_agent: str | None,
        ip_address: str | None,
        last_open_at: datetime | None = None,
        raw_open_count: int = 0,
        recent_batch_recipient_count: int = 0,
        accept_header: str | None = None,
        accept_language: str | None = None,
        ip_reputation: IPReputationResult | None = None,
    ) -> tuple[str, float, str]:
        """
        Evaluates open event characteristics across User-Agent, IP/network,
        send timing, batch patterns, request headers, and repetition patterns.
        
        Returns: (classification, confidence, reason)
        Valid classifications (PRD Section 23):
          - human_likely
          - proxy_likely
          - security_scanner_likely
          - automation_likely
          - unknown
        """
        ua_lower = (user_agent or "").lower().strip()

        # 0. Missing or empty User-Agent
        if not ua_lower:
            return "automation_likely", 0.90, "Missing or empty User-Agent header"

        # 1. Image Proxy Detection (User-Agent or Google proxy IP)
        if "googleimageproxy" in ua_lower:
            return "proxy_likely", 0.95, "Google Image Proxy prefetch/cache"

        if _match_network(ip_address, GOOGLE_PROXY_NETWORKS) or (ip_address and ip_address.startswith("66.249.")):
            return "proxy_likely", 0.92, f"Google Image Proxy egress IP ({ip_address})"

        for sig in IMAGE_PROXY_SIGNATURES:
            if sig in ua_lower:
                return "proxy_likely", 0.88, f"Known mail proxy signature: {sig}"

        # 2. Automated Security Scanner Detection (Signatures & Gateway Networks)
        for sig in SECURITY_SCANNER_SIGNATURES:
            if sig in ua_lower:
                return "security_scanner_likely", 0.95, f"Automated security scanner signature: {sig}"

        if _match_network(ip_address, MICROSOFT_SCANNER_NETWORKS):
            return "security_scanner_likely", 0.85, f"Microsoft Defender/Exchange scanner subnet ({ip_address})"

        if ip_reputation and ip_reputation.is_security_vendor:
            label = ip_reputation.org or ip_reputation.asn or ip_address
            return "security_scanner_likely", 0.92, f"Security vendor ASN ({label})"

        # 3. Automation / Bot / Headless Scripts
        for sig in AUTOMATION_SIGNATURES:
            if sig in ua_lower:
                return "automation_likely", 0.95, f"Automated client signature: {sig}"

        # 4. Timing Evaluation (widened window up to 10s with graded confidence)
        if sent_at:
            if sent_at.tzinfo is None:
                sent_at = sent_at.replace(tzinfo=UTC)
            if occurred_at.tzinfo is None:
                occurred_at = occurred_at.replace(tzinfo=UTC)

            delta_seconds = (occurred_at - sent_at).total_seconds()
            if 0 <= delta_seconds < 2.0:
                return "security_scanner_likely", 0.90, f"Instant open ({delta_seconds:.1f}s after send)"
            if 2.0 <= delta_seconds < 5.0:
                return "security_scanner_likely", 0.80, f"Rapid post-send open ({delta_seconds:.1f}s after send)"
            if 5.0 <= delta_seconds <= 10.0:
                return "security_scanner_likely", 0.70, f"Early post-send open ({delta_seconds:.1f}s after send)"

        # 5. Datacenter IP Detection on initial open (static CIDRs + live ASN lookup)
        if raw_open_count == 0:
            dc_provider = _match_datacenter_ip(ip_address)
            if dc_provider:
                return (
                    "security_scanner_likely",
                    0.85,
                    f"Datacenter IP ({dc_provider}: {ip_address}) on initial open",
                )
            if ip_reputation and ip_reputation.is_hosting:
                label = ip_reputation.org or ip_reputation.asn or ip_address
                return (
                    "security_scanner_likely",
                    0.88,
                    f"Live ASN datacenter IP ({label}) on initial open",
                )

        # 6. Batch open heuristic (multiple distinct recipients opening within seconds)
        if recent_batch_recipient_count >= 1:
            return (
                "automation_likely",
                0.78,
                f"Batch open pattern ({recent_batch_recipient_count + 1} distinct recipients within 30s)",
            )

        # 7. Rapid repeated-fetch / burst probe pattern (< 3.0s from previous open)
        if last_open_at:
            if last_open_at.tzinfo is None:
                last_open_at = last_open_at.replace(tzinfo=UTC)
            if occurred_at.tzinfo is None:
                occurred_at = occurred_at.replace(tzinfo=UTC)

            burst_delta = (occurred_at - last_open_at).total_seconds()
            if 0 <= burst_delta < 3.0 and raw_open_count >= 1:
                return "automation_likely", 0.80, f"Rapid repeated burst ({burst_delta:.1f}s after prior request)"

        # 8. Stealth scanner header pattern (browser UA with Accept: */* or missing Accept-Language)
        browser_tokens = ("mozilla", "applewebkit", "chrome", "safari", "firefox", "edge")
        is_browser_ua = any(b in ua_lower for b in browser_tokens) and len(ua_lower) > 35

        if is_browser_ua and (accept_header is not None or accept_language is not None):
            accept_clean = (accept_header or "").strip()
            lang_clean = (accept_language or "").strip()
            if accept_clean == "*/*" and not lang_clean:
                return (
                    "security_scanner_likely",
                    0.82,
                    "Stealth scanner headers (Accept: */* without Accept-Language)",
                )
            if not lang_clean:
                return (
                    "security_scanner_likely",
                    0.75,
                    "Stealth scanner headers (browser UA missing Accept-Language)",
                )

        # 9. Standard Interactive Browser User-Agent check
        if is_browser_ua:
            return "human_likely", 0.85, "Standard interactive browser user-agent"

        return "unknown", 0.50, "Unclassified user-agent pattern"

    @staticmethod
    def classify_click(
        user_agent: str | None,
        ip_address: str | None,
        accept_header: str | None = None,
        accept_language: str | None = None,
        ip_reputation: IPReputationResult | None = None,
    ) -> tuple[str, float, str]:
        """
        Classifies link click requests.
        Unlike image pixel opens (which are routinely loaded by proxies),
        link clicks represent intentional navigation unless originating from
        known automated URL scanners or security gateways.
        """
        ua_lower = (user_agent or "").lower().strip()

        # 1. Explicit security scanner or safe-link inspection crawler
        for sig in SECURITY_SCANNER_SIGNATURES:
            if sig in ua_lower:
                return "security_scanner_likely", 0.95, f"Automated link scanner signature: {sig}"

        if _match_network(ip_address, MICROSOFT_SCANNER_NETWORKS):
            return "security_scanner_likely", 0.85, f"Microsoft SafeLinks scanner subnet ({ip_address})"

        if ip_reputation and ip_reputation.is_security_vendor:
            label = ip_reputation.org or ip_reputation.asn or ip_address
            return "security_scanner_likely", 0.92, f"Security vendor ASN ({label})"

        # 2. Explicit automated crawler/spider
        for sig in ["spider", "crawler", "headless", "phantomjs", "puppeteer", "playwright", "selenium"]:
            if sig in ua_lower:
                return "automation_likely", 0.90, f"Automated crawler signature: {sig}"

        # 3. Stealth link scanner headers (Accept: */* without Accept-Language)
        if accept_header is not None or accept_language is not None:
            accept_clean = (accept_header or "").strip()
            lang_clean = (accept_language or "").strip()
            if accept_clean == "*/*" and not lang_clean:
                return (
                    "security_scanner_likely",
                    0.82,
                    "Stealth link scanner headers (Accept: */* without Accept-Language)",
                )

        return "human_likely", 0.95, "Interactive link click navigation"

"""Unit tests for bot and proxy event classifier."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.tracking.classifier import EventClassifier
from app.services.tracking.ip_reputation import IPReputationResult, IPReputationService


def test_google_image_proxy_classified_as_proxy():
    now = datetime.now(UTC)
    cls, conf, reason = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36 GoogleImageProxy",
        ip_address="66.249.93.1",
    )
    assert cls == "proxy_likely"
    assert conf >= 0.85
    assert "Google Image Proxy" in reason


def test_google_proxy_ip_recognized():
    now = datetime.now(UTC)
    cls, conf, reason = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0",
        ip_address="66.249.80.25",
    )
    assert cls == "proxy_likely"
    assert "Google Image Proxy egress IP" in reason


def test_microsoft_scanner_ip_recognized():
    now = datetime.now(UTC)
    cls, conf, reason = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0",
        ip_address="40.92.10.15",
    )
    assert cls == "security_scanner_likely"
    assert "Microsoft Defender/Exchange scanner subnet" in reason


def test_instant_open_classified_as_security_scanner():
    sent = datetime.now(UTC)
    occurred = sent + timedelta(milliseconds=400)  # 400ms after send

    cls, conf, _reason = EventClassifier.classify_open(
        sent_at=sent,
        occurred_at=occurred,
        user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
        ip_address="1.2.3.4",
    )
    assert cls == "security_scanner_likely"
    assert conf == 0.90


def test_graded_post_send_timing_windows():
    sent = datetime.now(UTC)
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"

    # 2-5s window -> 0.80
    cls_3s, conf_3s, reason_3s = EventClassifier.classify_open(
        sent_at=sent,
        occurred_at=sent + timedelta(seconds=3.2),
        user_agent=ua,
        ip_address="98.12.34.56",
    )
    assert cls_3s == "security_scanner_likely"
    assert conf_3s == 0.80
    assert "Rapid post-send open" in reason_3s

    # 5-10s window -> 0.70
    cls_8s, conf_8s, reason_8s = EventClassifier.classify_open(
        sent_at=sent,
        occurred_at=sent + timedelta(seconds=8.0),
        user_agent=ua,
        ip_address="98.12.34.56",
    )
    assert cls_8s == "security_scanner_likely"
    assert conf_8s == 0.70
    assert "Early post-send open" in reason_8s

    # >10s -> human_likely
    cls_15s, conf_15s, _ = EventClassifier.classify_open(
        sent_at=sent,
        occurred_at=sent + timedelta(seconds=15.0),
        user_agent=ua,
        ip_address="98.12.34.56",
    )
    assert cls_15s == "human_likely"
    assert conf_15s >= 0.80


def test_datacenter_ip_on_initial_open_classified_as_scanner():
    now = datetime.now(UTC)
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"

    # AWS IP on first open -> security_scanner_likely
    cls, conf, reason = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent=ua,
        ip_address="54.80.12.34",
        raw_open_count=0,
    )
    assert cls == "security_scanner_likely"
    assert conf == 0.85
    assert "Datacenter IP (AWS" in reason

    # Hetzner IP on first open -> security_scanner_likely
    cls_hz, _, reason_hz = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent=ua,
        ip_address="95.216.10.5",
        raw_open_count=0,
    )
    assert cls_hz == "security_scanner_likely"
    assert "Datacenter IP (Hetzner" in reason_hz

    # Subsequent open from datacenter IP (e.g. VPN) is not flagged by initial-open DC rule
    cls_sub, _, _ = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent=ua,
        ip_address="54.80.12.34",
        raw_open_count=1,
    )
    assert cls_sub == "human_likely"


def test_batch_open_pattern_classified_as_automation():
    now = datetime.now(UTC)
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"

    cls, conf, reason = EventClassifier.classify_open(
        sent_at=now - timedelta(hours=2),
        occurred_at=now,
        user_agent=ua,
        ip_address="98.12.34.56",
        recent_batch_recipient_count=2,
    )
    assert cls == "automation_likely"
    assert conf == 0.78
    assert "Batch open pattern" in reason


def test_stealth_scanner_headers_detected():
    now = datetime.now(UTC)
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"

    # Accept: */* and missing Accept-Language -> stealth scanner
    cls, conf, reason = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent=ua,
        ip_address="98.12.34.56",
        accept_header="*/*",
        accept_language=None,
    )
    assert cls == "security_scanner_likely"
    assert conf == 0.82
    assert "Stealth scanner headers" in reason

    # Normal browser headers -> human_likely
    cls_human, _, _ = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent=ua,
        ip_address="98.12.34.56",
        accept_header="image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        accept_language="en-US,en;q=0.9",
    )
    assert cls_human == "human_likely"


def test_security_scanner_signatures():
    now = datetime.now(UTC)
    for sig in ["Proofpoint", "Mimecast", "Barracuda", "VirusTotal"]:
        cls, conf, _reason = EventClassifier.classify_open(
            sent_at=now - timedelta(minutes=15),
            occurred_at=now,
            user_agent=f"Mozilla/5.0 (compatible; {sig}/1.0; +http://example.com)",
            ip_address="198.51.100.1",
        )
        assert cls == "security_scanner_likely"
        assert conf >= 0.90


def test_automated_client_signatures():
    now = datetime.now(UTC)
    for sig in ["python-requests/2.31.0", "curl/7.88.1", "Go-http-client/1.1", "Wget/1.21.3"]:
        cls, conf, _reason = EventClassifier.classify_open(
            sent_at=now - timedelta(minutes=15),
            occurred_at=now,
            user_agent=sig,
            ip_address="198.51.100.2",
        )
        assert cls == "automation_likely"


def test_empty_user_agent_classified_as_automation():
    now = datetime.now(UTC)
    cls, conf, reason = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent="",
        ip_address="198.51.100.3",
    )
    assert cls == "automation_likely"
    assert "Missing or empty" in reason


def test_rapid_burst_pattern_classified_as_automation():
    now = datetime.now(UTC)
    last_open = now - timedelta(seconds=1.2)  # Burst within 1.2s
    cls, conf, reason = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
        ip_address="98.12.34.56",
        last_open_at=last_open,
        raw_open_count=1,
    )
    assert cls == "automation_likely"
    assert "Rapid repeated burst" in reason


def test_interactive_browser_classified_as_human():
    sent = datetime.now(UTC) - timedelta(minutes=5)
    occurred = datetime.now(UTC)

    cls, conf, _reason = EventClassifier.classify_open(
        sent_at=sent,
        occurred_at=occurred,
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
        ip_address="98.12.34.56",
    )
    assert cls == "human_likely"
    assert conf >= 0.80


def test_click_classified_as_human_for_standard_browser():
    cls, conf, _reason = EventClassifier.classify_click(
        user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0.0.0",
        ip_address="98.12.34.56",
    )
    assert cls == "human_likely"
    assert conf >= 0.90


def test_click_classified_as_scanner_for_safelinks():
    cls, conf, reason = EventClassifier.classify_click(
        user_agent="Mozilla/5.0 (compatible; SafeLinks/1.0)",
        ip_address="40.92.1.2",
    )
    assert cls == "security_scanner_likely"
    assert "SafeLinks" in reason or "scanner" in reason


def test_click_classified_as_automation_for_headless_crawler():
    cls, conf, _reason = EventClassifier.classify_click(
        user_agent="HeadlessChrome/120.0.0.0",
        ip_address="198.51.100.4",
    )
    assert cls == "automation_likely"


def test_click_stealth_scanner_headers_detected():
    cls, conf, reason = EventClassifier.classify_click(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0",
        ip_address="98.12.34.56",
        accept_header="*/*",
        accept_language=None,
    )
    assert cls == "security_scanner_likely"
    assert conf == 0.82
    assert "Stealth link scanner headers" in reason


def test_live_ip_reputation_in_classifier():
    now = datetime.now(UTC)
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"

    # Security vendor ASN (e.g. Mimecast) -> always security_scanner_likely
    sec_rep = IPReputationResult(
        ip_address="91.220.42.10",
        is_hosting=True,
        is_security_vendor=True,
        asn="AS35432",
        org="Mimecast Services Limited",
    )
    cls_sec, conf_sec, reason_sec = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent=ua,
        ip_address="91.220.42.10",
        raw_open_count=1,
        ip_reputation=sec_rep,
    )
    assert cls_sec == "security_scanner_likely"
    assert conf_sec == 0.92
    assert "Mimecast" in reason_sec

    # Hosting ASN (e.g. DigitalOcean) on initial open -> security_scanner_likely
    host_rep = IPReputationResult(
        ip_address="104.248.10.20",
        is_hosting=True,
        is_security_vendor=False,
        asn="AS14061",
        org="DigitalOcean, LLC",
    )
    cls_host, conf_host, reason_host = EventClassifier.classify_open(
        sent_at=now - timedelta(minutes=10),
        occurred_at=now,
        user_agent=ua,
        ip_address="104.248.10.20",
        raw_open_count=0,
        ip_reputation=host_rep,
    )
    assert cls_host == "security_scanner_likely"
    assert conf_host == 0.88
    assert "Live ASN datacenter IP" in reason_host

    # Click from security vendor ASN -> security_scanner_likely
    cls_click, conf_click, _ = EventClassifier.classify_click(
        user_agent=ua,
        ip_address="91.220.42.10",
        ip_reputation=sec_rep,
    )
    assert cls_click == "security_scanner_likely"
    assert conf_click == 0.92


@pytest.mark.asyncio
async def test_ip_reputation_service_caching_and_fail_open():
    svc = IPReputationService()

    # Private IP should return None without any network call
    assert await svc.lookup("127.0.0.1") is None
    assert await svc.lookup("192.168.1.10") is None
    assert await svc.lookup(None) is None

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "status": "success",
        "isp": "DigitalOcean, LLC",
        "org": "DigitalOcean, LLC",
        "as": "AS14061 DigitalOcean, LLC",
        "hosting": True,
        "proxy": False,
    }

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.get.return_value = mock_resp

    with patch("app.services.tracking.ip_reputation.httpx.AsyncClient", return_value=mock_client):
        res1 = await svc.lookup("104.248.10.20")
        res2 = await svc.lookup("104.248.10.20")

    assert res1 is not None
    assert res1.is_hosting is True
    assert res1.org == "DigitalOcean, LLC"
    assert res2 == res1
    assert mock_client.get.await_count == 1  # Second call served from cache

    # Network error should fail open and return None
    mock_client_err = AsyncMock()
    mock_client_err.__aenter__.return_value = mock_client_err
    mock_client_err.get.side_effect = TimeoutError("timeout")

    with patch("app.services.tracking.ip_reputation.httpx.AsyncClient", return_value=mock_client_err):
        assert await svc.lookup("8.8.4.4") is None


"""/.well-known/assetlinks.json, for Android App Links (config/app_links.py)."""
import pytest

FINGERPRINT = "AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99"


@pytest.mark.django_db
def test_serves_the_statement_without_login(client, settings):
    settings.ANDROID_APP_LINK_FINGERPRINTS = [FINGERPRINT.lower(), " "]
    response = client.get("/.well-known/assetlinks.json")
    assert response.status_code == 200
    assert response["Content-Type"] == "application/json"
    assert response.json() == [
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": "com.crowdersoup.vtodo",
                "sha256_cert_fingerprints": [FINGERPRINT],
            },
        }
    ]


@pytest.mark.django_db
def test_not_found_until_a_fingerprint_is_set(client, settings):
    settings.ANDROID_APP_LINK_FINGERPRINTS = []
    assert client.get("/.well-known/assetlinks.json").status_code == 404


@pytest.mark.django_db
def test_only_get(client, settings):
    settings.ANDROID_APP_LINK_FINGERPRINTS = [FINGERPRINT]
    assert client.post("/.well-known/assetlinks.json").status_code == 405

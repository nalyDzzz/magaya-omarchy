"""Resolve one user's published Explorer application over HTTPS."""

import json
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree


LOOKUP = "https://lookup.magayacloud.com/api/GetNetworkIdGroup"
LOGIN = "/RDWeb/FeedLogin/WebFeedlogin.aspx?ReturnUrl=%2frdweb%2ffeed%2fwebfeed.aspx"
FEED = "/rdweb/feed/webfeed.aspx"


class DiscoveryError(ValueError):
    """Safe to display without revealing URLs, cookies or response bodies."""


def network_id(username):
    match = re.fullmatch(r"([0-9]{1,12})\.[\w.+-]{1,160}@magayacloud\.com", username, re.I | re.ASCII)
    if not match:
        raise DiscoveryError("Enter your full cloud login, like 12345.name@magayacloud.com.")
    return match[1]


def deployment(data, network):
    if not isinstance(data, dict) or data.get("ok") is False or data.get("availability") is False:
        raise DiscoveryError("Magaya could not locate an available deployment. Check the network ID.")
    group = data.get("group_name")
    if (str(data.get("network_id", network)) != network or not isinstance(group, str) or
            not re.fullmatch(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.magayacloud\.com/?",
                             group, re.I | re.ASCII)):
        raise DiscoveryError("Unexpected Magaya deployment. No credentials were sent.")
    return group.rstrip("/").lower()


def explorer_path(xml):
    try:
        root = ElementTree.fromstring(xml)
    except (ElementTree.ParseError, ValueError, LookupError):
        raise DiscoveryError("Magaya did not return an application feed. Check your sign-in requirements.") from None
    candidates = set()
    for resource in root.iter():
        alias = resource.get("Alias", "")
        if alias.casefold() != "expexpl" and not alias.casefold().startswith("expexpl-"):
            continue
        for item in resource.findall(".//{*}ResourceFile"):
            if item.get("FileExtension", "").lower() == ".rdp":
                candidates.add(item.get("URL", ""))
    if len(candidates) != 1:
        raise DiscoveryError("Expected one published Explorer app. Check access with your administrator.")
    path = candidates.pop()
    if (not path or len(path) > 4096 or path.startswith("//") or "\\" in path or
            not path.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in path) or
            urlsplit(path).scheme or "#" in path):
        raise DiscoveryError("Magaya returned an invalid Explorer link.")
    # Always construct the URL on the authenticated origin, never follow a feed host.
    return "/" + path.lstrip("/")


def read_response(response, limit):
    data = bytearray()
    for chunk in response.iter_content(16384):
        if len(data) + len(chunk) > limit:
            raise DiscoveryError("Magaya returned more data than expected.")
        data.extend(chunk)
    return bytes(data)


def get(session, url, limit, headers=None):
    with session.get(url, headers=headers, timeout=(8, 20), stream=True, allow_redirects=False) as reply:
        if reply.status_code != 200:
            raise DiscoveryError(f"Magaya did not return the requested resource (HTTP {reply.status_code}).")
        return read_response(reply, limit)


def authenticate(session, origin, auth):
    # RD Web FeedLogin returns the session ticket in the body on some deployments.
    with session.post(origin + LOGIN, auth=auth, json={}, stream=True,
                      timeout=(8, 20), allow_redirects=False) as reply:
        if reply.status_code in (401, 403):
            raise DiscoveryError("Magaya rejected the cloud sign-in. Check your account and password.")
        if reply.status_code not in (200, 302):
            raise DiscoveryError(f"Cloud sign-in failed (HTTP {reply.status_code}).")
        ticket = session.cookies.get(".ASPXAUTH")
        if not ticket and reply.status_code == 200:
            ticket = read_response(reply, 32768).decode("ascii").strip()
            if ticket.startswith('"'):
                ticket = json.loads(ticket)
        if not isinstance(ticket, str) or not re.fullmatch(r"[A-Za-z0-9+/%_.=-]{16,32768}", ticket):
            raise DiscoveryError("No Magaya sign-in ticket was returned. Check for additional login requirements.")
        return {"Cookie": ".ASPXAUTH=" + ticket}


def discover(username, password, ca_file, parse_profile):
    """Make a single sign-in attempt. Do not persist a session or a downloaded file."""
    network = network_id(username)
    try:
        import requests
        from requests_ntlm import HttpNtlmAuth
    except ImportError:
        raise DiscoveryError("Install python-requests-ntlm or rerun the Omarchy installer.") from None
    stage = "network lookup"
    try:
        with requests.Session() as session:
            session.trust_env = False  # No implicit .netrc credentials or environment proxies.
            session.verify = ca_file
            lookup = get(session, LOOKUP + "?network_id=" + network, 16384)
            origin = deployment(json.loads(lookup), network)
            session.cookies.clear()
            stage = "cloud sign-in"
            headers = authenticate(session, origin, HttpNtlmAuth(username, password))
            stage = "application feed"
            path = explorer_path(get(session, origin + FEED, 4 << 20, headers))
            stage = "Explorer profile"
            return parse_profile(get(session, origin + path, 1 << 20, headers))
    except DiscoveryError:
        raise
    except requests.exceptions.SSLError:
        raise DiscoveryError(f"Certificate verification failed during {stage}.") from None
    except Exception:
        # Library exceptions can include private endpoint names or response data.
        raise DiscoveryError(f"Could not complete {stage}. Check the connection and your Magaya deployment.") from None

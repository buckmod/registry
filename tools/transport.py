"""HTTP requests shared by registry discovery and release verification."""

from urllib.request import Request, urlopen


def open_registry(url, timeout):
    request = Request(url, headers={"User-Agent": "Buckmod/1 (registry client)"})
    return urlopen(request, timeout=timeout)

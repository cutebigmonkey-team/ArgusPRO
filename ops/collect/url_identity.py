"""Recognize the conventional www alias without accepting arbitrary subdomains."""
from urllib.parse import urlsplit,urlunsplit,urljoin


def same_site(left,right):
    from run import url_ok
    if not url_ok(left) or not url_ok(right):return False
    return urlsplit(left).hostname.removeprefix('www.')==urlsplit(right).hostname.removeprefix('www.')


def article_identity(candidate,page_url):
    target=urljoin(page_url,candidate)
    if not same_site(target,page_url):return None
    page=urlsplit(page_url);identity=urlsplit(target)
    # Canonical metadata does not require another request. Keep the catalog host
    # in the identity so www metadata does not create duplicate records.
    return urlunsplit((page.scheme,page.netloc,identity.path,identity.query,''))

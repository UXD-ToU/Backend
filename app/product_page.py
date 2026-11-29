import json
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from app.schemas import AnalysisResult


class JsonLdParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self.parts = None
        self.meta = defaultdict(list)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            value = text(attrs.get("content"))
            if key and value:
                self.meta[key].append(value)
        media_type = attrs.get("type") or ""
        if tag == "script" and media_type.split(";")[0].strip().lower() == "application/ld+json":
            self.parts = []

    def handle_data(self, data):
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.parts is not None:
            self.blocks.append("".join(self.parts))
            self.parts = None


def items(value):
    return value if isinstance(value, list) else [value]


def text(value):
    return (value.strip() or None) if isinstance(value, str) else None


def terms(value):
    return {
        term.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]
        for term in items(value) if isinstance(term, str)
    }


def price_of(offer):
    if offer.get("priceCurrency") != "KRW":
        return None
    field = "lowPrice" if "AggregateOffer" in terms(offer.get("@type")) else "price"
    return parse_price(offer.get(field))


def parse_price(raw_price):
    if not isinstance(raw_price, (int, float, str)) or isinstance(raw_price, bool):
        return None
    try:
        value = Decimal(str(raw_price))
    except InvalidOperation:
        return None
    if not value.is_finite() or not 0 <= value <= 2**53 - 1 or value != value.to_integral_value():
        return None
    return int(value)


def url_key(value, base_url):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        url = urlsplit(urljoin(base_url, value.strip()))
    except ValueError:
        return None
    if url.scheme not in {"http", "https"} or not url.netloc:
        return None
    # Ignore fragments but preserve query parameters, which can select product variants.
    return (url.netloc.lower(), url.path or "/", url.query)


def image_url(value, base_url):
    if isinstance(value, dict):
        value = value.get("contentUrl") or value.get("url") or value.get("@id")
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        absolute = urljoin(base_url, value.strip())
        parsed = urlsplit(absolute)
    except ValueError:
        return None
    if parsed.scheme in {"http", "https"} and parsed.hostname and parsed.username is None and parsed.password is None:
        return absolute
    return None


def is_musinsa_product_url(url: str) -> bool:
    page = urlsplit(url)
    return page.hostname == "www.musinsa.com" and bool(re.fullmatch(r"/products/[0-9]+/?", page.path))


def page_metadata(meta, base_url, *, has_product):
    def first(*keys):
        return next((meta[key][0] for key in keys if meta.get(key)), None)

    page = urlsplit(base_url)
    ably_goods = page.hostname in {"mobile.a-bly.com", "m.a-bly.com"} and bool(
        re.fullmatch(r"/goods/[0-9]+/?", page.path)
    )
    canonical = url_key(first("og:url"), base_url) if is_musinsa_product_url(base_url) else None
    musinsa_product = canonical is not None and (
        canonical[0] == page.hostname and canonical[1].rstrip("/") == page.path.rstrip("/")
    )
    if not (
        has_product or ably_goods or musinsa_product
        or first("og:type") == "product" or meta.get("product:price:amount")
    ):
        return AnalysisResult()

    name = first("og:title", "twitter:title")
    if ably_goods and name and name.endswith(" - 에이블리"):
        name = text(name.removesuffix(" - 에이블리"))

    prices = []
    for namespace in ("product", "og"):
        amounts = meta.get(f"{namespace}:price:amount", [])
        currencies = meta.get(f"{namespace}:price:currency", [])
        if len(currencies) == 1:
            currencies = currencies * len(amounts)
        if len(currencies) == len(amounts):
            prices.extend(price for amount, currency in zip(amounts, currencies)
                          if currency == "KRW" and (price := parse_price(amount)) is not None)

    images = (value for key in ("og:image:secure_url", "og:image", "og:image:url", "twitter:image")
              for value in meta.get(key, []))
    return AnalysisResult(
        name=name,
        brand=first("product:brand", "og:brand"),
        price=min(prices, default=None),
        image_url=next((url for value in images if (url := image_url(value, base_url))), None),
    )


def parse_product_page(html: str, base_url: str, *, matching_images: tuple[str, ...] | None = None) -> AnalysisResult:
    parser = JsonLdParser()
    parser.feed(html)
    nodes = []
    primary = []

    def collect(value, is_primary=False, depth=0):
        if depth > 32:
            return
        for node in items(value):
            if not isinstance(node, dict):
                continue
            nodes.append(node)
            if is_primary:
                primary.append(node)
            collect(node.get("@graph"), depth=depth + 1)
            collect(node.get("mainEntity"), is_primary=True, depth=depth + 1)
            collect(node.get("hasVariant"), depth=depth + 1)
            collect(node.get("offers"), depth=depth + 1)

    for block in parser.blocks:
        try:
            collect(json.loads(block))
        except (ValueError, RecursionError):
            continue

    by_id = {}
    for node in nodes:
        if isinstance(node.get("@id"), str):
            key = urljoin(base_url, node["@id"])
            if key not in by_id or len(by_id[key]) < len(node):
                by_id[key] = node

    def resolve(node):
        if isinstance(node, dict) and isinstance(node.get("@id"), str):
            return by_id.get(urljoin(base_url, node["@id"]), node)
        return node if isinstance(node, dict) else {}

    products = [node for node in nodes if terms(node.get("@type")) & {"Product", "ProductGroup"}]
    if not products:
        return page_metadata(parser.meta, base_url, has_product=False) if matching_images is None else AnalysisResult()

    groups = [node for node in products if "ProductGroup" in terms(node.get("@type")) or node.get("hasVariant")]
    variants = {id(resolve(v)) for group in groups for v in items(group.get("hasVariant"))}
    roots = [node for node in products if id(node) not in variants] or products

    if matching_images is not None:
        matches = {key for image in matching_images if (key := url_key(image, base_url))}
        eligible = []
        for node in products:
            for image in items(node.get("image")):
                if url_key(image_url(image, base_url), base_url) in matches:
                    eligible.append(node)
                    break
        if not eligible:
            return AnalysisResult()
        roots = eligible
    else:
        explicit = {id(resolve(node)) for node in primary}
        selected = [node for node in roots if id(node) in explicit]
        exact = [node for node in roots if url_key(node.get("url"), base_url) == url_key(base_url, base_url)]
        roots = selected or exact or roots

    if len(roots) != 1:
        return AnalysisResult()

    product = roots[0]
    brand = product.get("brand")
    if isinstance(brand, dict):
        brand = resolve(brand).get("name")
    variants = [resolve(v) for v in items(product.get("hasVariant"))]
    variants = [v for v in variants if v]
    prices = []
    pending = [value for node in [product, *variants] for value in items(node.get("offers"))]
    visited = set()
    while pending:
        offer = resolve(pending.pop())
        if not offer or id(offer) in visited:
            continue
        visited.add(id(offer))
        price = price_of(offer)
        if price is not None:
            prices.append(price)
        if "AggregateOffer" in terms(offer.get("@type")):
            pending.extend(items(offer.get("offers")))
    metadata = page_metadata(parser.meta, base_url, has_product=True) if matching_images is None else AnalysisResult()
    if metadata.price is not None:
        prices.append(metadata.price)
    product_image = next(
        (url for value in items(product.get("image")) if (url := image_url(value, base_url))),
        None,
    )
    return AnalysisResult(
        name=text(product.get("name")) or metadata.name,
        brand=text(brand) or metadata.brand,
        price=min(prices, default=None),
        image_url=product_image or metadata.image_url,
    )

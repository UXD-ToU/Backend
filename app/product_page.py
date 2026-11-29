import json
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from app.schemas import AnalysisResult


class JsonLdParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self.parts = None

    def handle_starttag(self, tag, attrs):
        media_type = dict(attrs).get("type") or ""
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
    raw_price = offer.get(field)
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
        return AnalysisResult()

    groups = [node for node in products if "ProductGroup" in terms(node.get("@type")) or node.get("hasVariant")]
    variants = {id(resolve(v)) for group in groups for v in items(group.get("hasVariant"))}
    roots = [node for node in products if id(node) not in variants] or products

    if matching_images is not None:
        matches = {key for image in matching_images if (key := url_key(image, base_url))}
        eligible = []
        for node in products:
            for image in items(node.get("image")):
                if isinstance(image, dict):
                    image = image.get("contentUrl") or image.get("url") or image.get("@id")
                if url_key(image, base_url) in matches:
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
    return AnalysisResult(name=text(product.get("name")), brand=text(brand), price=min(prices, default=None))

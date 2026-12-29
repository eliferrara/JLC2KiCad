"""Fetch part data from JLCPCB and drawings from EasyEDA.

JLCPCB's part endpoint supplies the details (the same data the JLCPCB library in
KiCad's Plugin and Content Manager is made from); EasyEDA supplies the symbol,
footprint and 3D model. Only the standard library is used, since KiCad's bundled
Python on Windows and macOS offers no easy way to install packages.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__, paths
from .sexpr import write_atomic

log = logging.getLogger(__name__)

PART_RE = re.compile(r"C\d+")

_JLC_DETAIL = (
    "https://cart.jlcpcb.com/shoppingCart/smtGood/getComponentDetail?componentCode="
)
_JLC_SEARCH = (
    "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/"
    "selectSmtComponentList/v2"
)
_EDA_PRODUCT = "https://easyeda.com/api/products/{}/svgs"
_EDA_COMPONENT = "https://easyeda.com/api/components/{}"
# The bucket name is a constant in EasyEDA's own viewer (smt-gl-engine.js).
_EDA_STEP = "https://modules.easyeda.com/qAxj6KHrDKw4blvCG8QJPs7Y/{}"
_EDA_OBJ = "https://easyeda.com/analyzer/api/3dmodel/{}"

_DAY = 86400
_STOCK_AGE = _DAY  # stock and prices go stale quickly
_MAX_AGE = 30 * _DAY


class ApiError(Exception):
    """A request failed, or the part does not exist."""


@dataclass
class Part:
    """A part, described the way the PCM's JLCPCB library describes it."""

    lcsc: str
    mpn: str = ""
    manufacturer: str = ""
    description: str = ""
    package: str = ""
    datasheet: str = ""
    image_url: str = ""
    prefix: str = ""
    stock: str = ""
    price: str = ""
    process: str = ""
    minimum_qty: str = ""
    attrition_qty: str = ""
    part_class: str = ""
    category: str = ""
    attributes: dict[str, str] = field(default_factory=dict)

    @property
    def value(self) -> str:
        """``10kΩ`` for a resistor, capacitor or inductor; else the part number."""
        kind = {"R": "Resistance", "C": "Capacitance", "L": "Inductance"}
        return self.attributes.get(kind.get(self.prefix, ""), "") or self.mpn

    @property
    def symbol_name(self) -> str:
        """``0603,10kΩ`` for passives, else the part number, as in the PCM library."""
        if self.value != self.mpn and self.package:
            return f"{self.package},{self.value}"
        return self.mpn or self.lcsc

    def properties(self) -> list[tuple[str, str]]:
        """Symbol fields after Description, in the PCM library's names and order."""
        fields = {
            "LCSC": self.lcsc,
            "Stock": self.stock,
            "Price": self.price,
            "Process": self.process,
            "Minimum Qty": self.minimum_qty,
            "Attrition Qty": self.attrition_qty,
            "Class": self.part_class,
            "Category": self.category,
            "Manufacturer": self.manufacturer,
            "Part": self.mpn,
        }
        result = [(name, text) for name, text in fields.items() if text]
        # KiCad compares field names without regard to case, and rejects duplicates.
        taken = {name.lower() for name in fields} | {
            "reference", "value", "footprint", "datasheet", "description",
            "ki_keywords", "ki_fp_filters",
        }  # fmt: skip
        for name, text in self.attributes.items():
            if name.lower() not in taken:
                taken.add(name.lower())
                result.append((name, text))
        return result + [("ki_keywords", self.lcsc)]


@dataclass
class Drawing:
    """An EasyEDA symbol unit or footprint."""

    title: str
    shapes: list[str]
    origin: tuple[float, float]
    params: dict[str, str]


def _clean(text: object) -> str:
    """JLCPCB writes ℃ as one character; the PCM library writes °C."""
    return str(text or "").replace("℃", "°C").strip()


def _price(value: float | None) -> str:
    if not value:
        return ""
    return f"{value:.3f}USD" if value >= 0.001 else f"{value:.4f}USD"


def _ssl_context() -> ssl.SSLContext:
    """The default CA certificates, plus those KiCad's bundled Python may lack."""
    context = ssl.create_default_context()
    if not context.get_ca_certs():
        try:
            import certifi

            context.load_verify_locations(certifi.where())
        except ImportError:
            if Path("/etc/ssl/cert.pem").is_file():
                context.load_verify_locations("/etc/ssl/cert.pem")
    return context


class Client:
    """HTTP with retries, a delay between requests to a host, and a disk cache."""

    def __init__(self, cache: Path | None = None, delay: float = 0.5, retries: int = 3):
        self._cache = cache or paths.cache_dir()
        self._delay = delay
        self._retries = retries
        self._last: dict[str, float] = {}
        self._ssl = _ssl_context()
        self._prune()

    # -- Parts ---------------------------------------------------------------

    def part(self, lcsc: str) -> Part:
        """Everything known about a part. Raises ApiError if there is no such part."""
        reply = self._json(_JLC_DETAIL + lcsc, _STOCK_AGE, lambda r: r.get("data"))
        data = reply.get("data")
        if not data:
            return self._part_from_easyeda(lcsc)

        library_type = data.get("componentLibraryType")
        if library_type == "base":
            part_class = "Basic Component"
        elif self._is_preferred(lcsc):
            part_class = "Preferred Component"
        else:
            part_class = "Extended Component"

        categories = (data.get("firstSortName"), data.get("secondSortName"))
        attributes = {
            _clean(a.get("attribute_name_en")): _clean(a.get("attribute_value_name"))
            for a in data.get("attributes") or []
        }
        return Part(
            lcsc=lcsc,
            mpn=_clean(data.get("componentModelEn")),
            manufacturer=_clean(data.get("componentBrandEn")),
            description=_clean(data.get("describe")),
            package=_clean(data.get("componentSpecificationEn")),
            datasheet=data.get("dataManualUrl") or "",
            image_url=data.get("productBigImageAccessIdUrl")
            or data.get("minImageAccessIdUrl")
            or "",
            prefix=_clean(data.get("componentDesignator")),
            stock=str(data.get("stockCount") or 0),
            price=_price(data.get("initialPrice")),
            process=_clean(data.get("assemblyProcess")),
            minimum_qty=str(data.get("leastNumber") or 1),
            attrition_qty=str(data.get("lossNumber") or 0),
            part_class=part_class,
            category=",".join(_clean(c) for c in categories if c),
            attributes={k: v for k, v in attributes.items() if k and v.strip("-")},
        )

    def _part_from_easyeda(self, lcsc: str) -> Part:
        """The little EasyEDA knows, for parts JLCPCB does not list."""
        log.warning("%s is not in JLCPCB's catalogue; using EasyEDA's details", lcsc)
        uuids = self.uuids(lcsc)
        drawing = self.drawing(uuids[0])
        params = drawing.params
        values = ("Resistance", "Capacitance", "Inductance", "Frequency")
        return Part(
            lcsc=lcsc,
            mpn=_clean(params.get("Manufacturer Part")) or drawing.title,
            manufacturer=_clean(params.get("Manufacturer")),
            description=drawing.title,
            package=_clean(params.get("package")),
            datasheet=params.get("link") or "",
            prefix=_clean(params.get("pre")).split("?")[0],
            attributes={k: _clean(params[k]) for k in values if params.get(k)},
        )

    def _is_preferred(self, lcsc: str) -> bool:
        """Only JLCPCB's search says which extended parts are preferred."""
        query = {"keyword": lcsc, "currentPage": 1, "pageSize": 5}
        try:
            reply = self._json(_JLC_SEARCH, _MAX_AGE, lambda r: r.get("data"), query)
            found = reply["data"]["componentPageInfo"]["list"] or []
            return any(
                p.get("componentCode") == lcsc and p.get("preferredComponentFlag")
                for p in found
            )
        except (ApiError, KeyError, TypeError) as exc:
            log.warning("Could not tell whether %s is a preferred part: %s", lcsc, exc)
            return False

    def image(self, part: Part) -> bytes | None:
        try:
            return self._get(part.image_url, _MAX_AGE) if part.image_url else None
        except ApiError as exc:
            log.warning("No image for %s: %s", part.lcsc, exc)
            return None

    # -- Drawings ------------------------------------------------------------

    def uuids(self, lcsc: str) -> list[str]:
        """EasyEDA ids of a part's drawings: symbols first, then the footprint."""
        url = _EDA_PRODUCT.format(lcsc)
        reply = self._json(url, _MAX_AGE, lambda r: r.get("result"))
        if not reply.get("success") or not reply.get("result"):
            raise ApiError(
                f"{lcsc} does not exist, or EasyEDA has no symbol and footprint for it"
            )
        return [entry["component_uuid"] for entry in reply["result"]]

    def drawing(self, uuid: str) -> Drawing:
        url = _EDA_COMPONENT.format(uuid)
        reply = self._json(url, _MAX_AGE, lambda r: r.get("result"))
        try:
            result = reply["result"]
            data = result["dataStr"]
            head = data["head"]
            return Drawing(
                title=result.get("title") or "",
                shapes=data["shape"],
                origin=(float(head["x"]), float(head["y"])),
                params=head.get("c_para") or {},
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ApiError(f"EasyEDA sent an unusable drawing ({uuid})") from exc

    def step_model(self, uuid: str) -> bytes | None:
        return self._model(_EDA_STEP.format(uuid))

    def obj_model(self, uuid: str) -> str | None:
        data = self._model(_EDA_OBJ.format(uuid))
        return data.decode("utf-8", "replace") if data else None

    def _model(self, url: str) -> bytes | None:
        try:
            return self._get(url, _MAX_AGE)
        except ApiError as exc:
            log.warning("3D model not available: %s", exc)
            return None

    # -- HTTP ----------------------------------------------------------------

    def _json(self, url: str, max_age: float, cacheable, payload=None) -> dict:
        def check(body: bytes) -> bool:
            return bool(cacheable(json.loads(body)))

        try:
            return json.loads(self._get(url, max_age, payload, check))
        except ValueError as exc:
            raise ApiError(f"Unexpected reply from {urlsplit(url).netloc}") from exc

    def _get(self, url: str, max_age: float, payload=None, check=None) -> bytes:
        key = url + (json.dumps(payload) if payload else "")
        path = self._cache / hashlib.sha256(key.encode()).hexdigest()
        try:
            if time.time() - path.stat().st_mtime < max_age:
                return path.read_bytes()
        except OSError:
            pass
        body = self._request(url, payload)
        if check is None or check(body):
            try:
                write_atomic(path, body)
            except OSError as exc:
                log.warning("Could not write to the cache: %s", exc)
        return body

    def _request(self, url: str, payload=None) -> bytes:
        host = urlsplit(url).netloc
        # EasyEDA answers 403 to the default user agents of Python's HTTP libraries.
        headers = {"User-Agent": f"JLC2KiCad/{__version__}", "Accept": "*/*"}
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode()
        request = urllib.request.Request(url, data, headers)

        error: Exception | None = None
        for attempt in range(self._retries):
            wait = self._last.get(host, 0) + self._delay - time.monotonic()
            if attempt:
                wait = max(wait, 2 ** (attempt - 1))
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()
            log.debug("GET %s (attempt %d)", url, attempt + 1)
            try:
                with urllib.request.urlopen(
                    request, timeout=30, context=self._ssl
                ) as reply:
                    return reply.read()
            except urllib.error.HTTPError as exc:
                error = exc
                if exc.code != 429 and exc.code < 500:
                    break
            except OSError as exc:  # includes URLError, timeouts and resets
                error = exc
        raise ApiError(f"{host}: {error}") from error

    def _prune(self) -> None:
        try:
            for path in self._cache.iterdir():
                if time.time() - path.stat().st_mtime > _MAX_AGE:
                    path.unlink()
        except OSError:
            pass

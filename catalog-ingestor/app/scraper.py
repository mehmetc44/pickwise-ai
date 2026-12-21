"""WAF-aware, resumable Koton product scraper with URL-slug color recovery."""

from __future__ import annotations

import csv
import hashlib
import html
import json
import re
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)

from app.color_normalizer import resolve_color
from app.config import CATEGORY_WEIGHTS, DEFAULT_MODELS_CSV, DEFAULT_VARIANTS_CSV
from app.sitemap import SitemapUrlStream, fetch_sitemap_product_urls

BASE_URL = "https://www.koton.com"
console = Console()

VARIANT_CSV_COLUMNS = [
    "product_id",
    "model_group_id",
    "sku",
    "name",
    "brand",
    "gender",
    "color",
    "price",
    "currency",
    "availability",
    "category_path",
    "description",
    "fabric",
    "sizes",
    "attributes",
    "images",
    "product_url",
]

MODEL_CSV_COLUMNS = [
    "model_group_id",
    "representative_product_id",
    "name",
    "brand",
    "gender",
    "category_path",
    "description",
    "fabric",
    "attributes",
    "variant_count",
    "colors",
    "color_options",
]

HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
}

PRODUCT_PATH_RE = re.compile(r"^/([a-z0-9-]+-(\d{6,}))/?$")
KEY_VALUE_RE = re.compile(r"^([^:]{1,60}):\s*(.+)$")
GENDER_VALUES = {"Kadın", "Erkek", "Çocuk", "Unisex"}
FABRIC_LABEL_KEYWORDS = ("dış", "astar", "ana kumaş", "kumaş", "iç", "garni")
SIZE_PLACEHOLDERS = {"beden seçiniz", "seçiniz", "tümü", ""}
VALID_SIZE_RE = re.compile(
    r"^(XXS|XS|S|M|L|XL|XXL|XXXL|2XL|3XL|4XL|STANDART|TEK BEDEN|\d{2}(?:[/-]\d{2})?)$",
    re.I,
)

_thread_local = threading.local()
_thread_clients: list[httpx.Client] = []
_clients_lock = threading.Lock()


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def unescape_html_deep(raw_html: str) -> str:
    text = raw_html
    for _ in range(2):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    return text


def compute_model_group_id(name: str, category_path: str) -> str:
    """Compute stable 16-char model key from normalized category path and product name."""
    key = f"{normalize_space(category_path).lower()}|{normalize_space(name).lower()}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def normalize_product_url(href: str) -> tuple[str, str] | None:
    parsed = urlparse(href)
    if parsed.netloc and "koton.com" not in parsed.netloc:
        return None
    match = PRODUCT_PATH_RE.match(parsed.path)
    if not match:
        return None
    slug_with_id, product_id = match.groups()
    return f"{BASE_URL}/{slug_with_id}/", product_id


def extract_category_product_urls(page_html: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(page_html, "lxml")
    found: list[tuple[str, str]] = []
    seen_local: set[str] = set()
    for anchor in soup.select("a[href]"):
        normalized = normalize_product_url(anchor["href"])
        if not normalized:
            continue
        url, pid = normalized
        if pid not in seen_local:
            seen_local.add(pid)
            found.append((url, pid))
    return found


def parse_json_ld(soup: BeautifulSoup) -> tuple[dict[str, Any], list[str]]:
    product_ld: dict[str, Any] = {}
    breadcrumbs: list[str] = []

    for script in soup.find_all("script", type="application/ld+json"):
        raw = (script.string or "").strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        items = data if isinstance(data, list) else [data]
        for entry in items:
            if not isinstance(entry, dict):
                continue
            ld_type = entry.get("@type")
            if ld_type == "Product" and not product_ld:
                product_ld = entry
            elif ld_type == "BreadcrumbList" and not breadcrumbs:
                for elem in entry.get("itemListElement", []):
                    if not isinstance(elem, dict):
                        continue
                    name = elem.get("name")
                    if not name and isinstance(elem.get("item"), dict):
                        name = elem["item"].get("name")
                    if name:
                        breadcrumbs.append(normalize_space(str(name)))

    return product_ld, breadcrumbs


def extract_description_and_attributes(
    soup: BeautifulSoup,
    raw_html: str,
) -> tuple[str, dict[str, str]]:
    target_html = ""
    for item in soup.select("div.product-info__list-item"):
        text = item.get_text(" ", strip=True)
        if "ürün özellikleri" in text.lower():
            target_html = unescape_html_deep(item.decode_contents())
            break

    if not target_html:
        match = re.search(r"&lt;strong&gt;\s*Ürün Özellikleri.{0,6000}?</div>", raw_html, re.S)
        if not match:
            return "", {}
        target_html = unescape_html_deep(match.group(0))

    block_soup = BeautifulSoup(target_html, "lxml")
    attributes: dict[str, str] = {}
    description_parts: list[str] = []

    for raw_line in block_soup.get_text("\n").splitlines():
        line = normalize_space(raw_line)
        if not line or line.lower() == "ürün özellikleri":
            continue

        kv_match = KEY_VALUE_RE.match(line)
        if kv_match:
            key, val = kv_match.group(1).strip(), kv_match.group(2).strip()
            if key.lower() not in ("http", "https") and val:
                attributes[key] = val
                continue

        description_parts.append(line)

    return normalize_space(" ".join(description_parts)), attributes


def extract_fabric_items(soup: BeautifulSoup) -> tuple[str, dict[str, str]]:
    fabric_parts: list[str] = []
    fabric_attrs: dict[str, str] = {}

    for item in soup.select("div.product-info__list-item"):
        text = normalize_space(item.get_text(" ", strip=True))
        if not text or "ürün özellikleri" in text.lower() or "<p>" in text.lower():
            continue
        strong = item.find("strong")
        label = normalize_space(strong.get_text(" ", strip=True)) if strong else ""
        if not label:
            continue

        is_fabric = any(kw in label.lower() for kw in FABRIC_LABEL_KEYWORDS) or (
            "%" in text and len(text) < 200
        )
        if not is_fabric:
            continue

        if ":" in text:
            key, val = text.split(":", 1)
            key, val = key.strip(), val.strip()
            if key and val:
                fabric_parts.append(f"{key}: {val}")
                fabric_attrs[key] = val
                continue

        fabric_parts.append(text)

    return " | ".join(fabric_parts), fabric_attrs


def extract_sizes(soup: BeautifulSoup) -> list[str]:
    for select in soup.select("pz-select.js-fis-variant-select, select, pz-select"):
        options = [normalize_space(opt.get_text(" ", strip=True)) for opt in select.select("option")]
        if any("beden seçiniz" in o.lower() for o in options) or "js-fis-variant-select" in (
            select.get("class") or []
        ):
            sizes = [o for o in options if o.lower() not in SIZE_PLACEHOLDERS and VALID_SIZE_RE.match(o)]
            if sizes:
                return sizes

    btn_sizes: list[str] = []
    for el in soup.select("[class*='size'] button, [class*='size'] option, [data-size]"):
        val = normalize_space(el.get("data-size") or el.get_text(" ", strip=True))
        if val and VALID_SIZE_RE.match(val) and val not in btn_sizes:
            btn_sizes.append(val)
    return btn_sizes


def parse_product_page(page_html: str, url: str, fallback_id: str) -> dict[str, Any] | None:
    """Parse a Koton product page HTML into a normalized variant dict."""
    soup = BeautifulSoup(page_html, "lxml")
    product_ld, breadcrumbs = parse_json_ld(soup)
    if not product_ld:
        return None

    name = normalize_space(str(product_ld.get("name", "")))
    if not name:
        return None

    brand_raw = product_ld.get("brand", "Koton")
    brand = (
        normalize_space(str(brand_raw.get("name", "Koton")))
        if isinstance(brand_raw, dict)
        else normalize_space(str(brand_raw or "Koton"))
    )

    offers_raw = product_ld.get("offers", {})
    offer = offers_raw[0] if isinstance(offers_raw, list) and offers_raw else offers_raw
    if not isinstance(offer, dict):
        offer = {}

    price = offer.get("price", "")
    currency = offer.get("priceCurrency", "TRY")
    availability = str(offer.get("availability", "")).replace("https://schema.org/", "").strip()

    images_raw = product_ld.get("image", [])
    if isinstance(images_raw, str):
        images = [images_raw]
    elif isinstance(images_raw, list):
        images = [str(img) for img in images_raw if img]
    else:
        images = []

    clean_crumbs = [normalize_space(html.unescape(c)) for c in breadcrumbs if c.lower() != "anasayfa"]
    if clean_crumbs and clean_crumbs[-1].lower() == name.lower():
        clean_crumbs = clean_crumbs[:-1]
    elif len(clean_crumbs) >= 2 and name.lower() in clean_crumbs[-1].lower():
        clean_crumbs = clean_crumbs[:-1]
    # Keep at most 3 taxonomy levels so product titles never leak into category_path
    clean_crumbs = clean_crumbs[:3]

    category_path = " > ".join(clean_crumbs)
    gender = clean_crumbs[0] if clean_crumbs and clean_crumbs[0] in GENDER_VALUES else ""

    description, attributes = extract_description_and_attributes(soup, page_html)
    fabric, fabric_attrs = extract_fabric_items(soup)
    attributes.update(fabric_attrs)
    sizes = extract_sizes(soup)

    url_match = PRODUCT_PATH_RE.match(urlparse(url).path)
    product_id = url_match.group(2) if url_match else str(product_ld.get("sku") or fallback_id)
    model_group_id = compute_model_group_id(name, category_path)
    product_url = str(product_ld.get("url") or url)
    clean_color = resolve_color(str(product_ld.get("color", "")), product_url)

    return {
        "product_id": product_id,
        "model_group_id": model_group_id,
        "sku": str(product_ld.get("sku", "")),
        "name": name,
        "brand": brand,
        "gender": gender,
        "color": clean_color,
        "price": price,
        "currency": currency,
        "availability": availability,
        "category_path": category_path,
        "description": description,
        "fabric": fabric,
        "sizes": json.dumps(sizes, ensure_ascii=False),
        "attributes": json.dumps(attributes, ensure_ascii=False),
        "images": json.dumps(images, ensure_ascii=False),
        "product_url": product_url,
    }


class WeightedCategoryStream:
    """Emit product URLs across weighted Koton categories with resumable pagination."""

    def __init__(
        self,
        client: httpx.Client,
        cat_weights: dict[str, int],
        seen_ids: set[str],
        delay: float,
        state_path: Path | None = None,
        on_status: Callable[[str], None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.client = client
        self.cat_weights = cat_weights
        self.slugs = list(cat_weights.keys())
        self.cursor = 0
        self.seen_ids = seen_ids
        self.delay = delay
        self.state_path = state_path
        self.on_status = on_status
        self.stop_event = stop_event
        self.consecutive_blocks = 0
        self.blocked = False
        self.state: dict[str, dict[str, Any]] = {
            slug: {
                "page": 1,
                "buffer": [],
                "exhausted": False,
                "empty_streak": 0,
                "last_page_sig": None,
            }
            for slug in cat_weights
        }
        if state_path and state_path.exists():
            self._load_state(state_path)

    def _load_state(self, state_path: Path) -> None:
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            self.cursor = int(data.get("cursor", 0)) % max(1, len(self.slugs))
            pages = data.get("pages", {})
            exhausted = set(data.get("exhausted", []))
            for slug in self.slugs:
                if slug in pages:
                    self.state[slug]["page"] = max(1, int(pages[slug]))
                if slug in exhausted:
                    self.state[slug]["exhausted"] = True
        except Exception:
            pass

    def save_state(self) -> None:
        if not self.state_path:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "cursor": self.cursor,
            "pages": {s: st["page"] for s, st in self.state.items() if st["page"] > 1},
            "exhausted": [s for s, st in self.state.items() if st["exhausted"]],
        }
        self.state_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def has_active_categories(self) -> bool:
        if self.blocked or (self.stop_event and self.stop_event.is_set()):
            return False
        return any(not s["exhausted"] or s["buffer"] for s in self.state.values())

    def _fetch_category_page(self, cat_url: str) -> httpx.Response | None:
        for attempt in range(2):
            try:
                resp = self.client.get(cat_url)
                if resp.status_code == 200:
                    self.consecutive_blocks = 0
                    return resp
                if resp.status_code in (403, 405, 429):
                    self.consecutive_blocks += 1
                    console.print(f"[yellow]WAF/block response ({resp.status_code}):[/yellow] {cat_url}")
                    if self.consecutive_blocks >= 5:
                        self.blocked = True
                        console.print(
                            "[red]5 consecutive 403/405/429 responses; saving progress and stopping.[/red]"
                        )
                        return None
                    if attempt == 0:
                        time.sleep(3.0)
                        continue
                return None
            except httpx.HTTPError:
                if attempt == 0:
                    time.sleep(1.0)
                    continue
                return None
        return None

    def next_batch(self, max_urls: int) -> list[tuple[str, str]]:
        batch: list[tuple[str, str]] = []
        n_slugs = len(self.slugs)
        if n_slugs == 0:
            return batch

        while len(batch) < max_urls and self.has_active_categories():
            progressed = False
            base_cursor = self.cursor
            for offset in range(n_slugs):
                if len(batch) >= max_urls or self.blocked or (self.stop_event and self.stop_event.is_set()):
                    break
                idx = (base_cursor + offset) % n_slugs
                slug = self.slugs[idx]
                weight = self.cat_weights[slug]
                cat = self.state[slug]
                if cat["exhausted"] and not cat["buffer"]:
                    continue

                taken = 0
                while taken < weight and len(batch) < max_urls and not self.blocked and not (self.stop_event and self.stop_event.is_set()):
                    while not cat["buffer"] and not cat["exhausted"] and not self.blocked and not (self.stop_event and self.stop_event.is_set()):
                        page = cat["page"]
                        if self.on_status:
                            self.on_status(f"listing {slug} p.{page} ({len(batch)}/{max_urls})")
                        cat_url = f"{BASE_URL}/{slug}/" if page == 1 else f"{BASE_URL}/{slug}/?page={page}"
                        resp = self._fetch_category_page(cat_url)
                        if resp is None:
                            if not self.blocked:
                                cat["exhausted"] = True
                            break

                        raw_urls = extract_category_product_urls(resp.text)
                        if not raw_urls:
                            cat["exhausted"] = True
                            break

                        # Stop immediately if the site returns a repeated page (clamped pagination)
                        page_sig = frozenset(pid for _, pid in raw_urls)
                        if page_sig == cat["last_page_sig"]:
                            cat["exhausted"] = True
                            break
                        cat["last_page_sig"] = page_sig

                        candidates = [item for item in raw_urls if item[1] not in self.seen_ids]
                        cat["page"] += 1
                        if self.delay > 0:
                            time.sleep(self.delay)

                        if candidates:
                            cat["empty_streak"] = 0
                            cat["buffer"].extend(candidates)
                        else:
                            cat["empty_streak"] += 1
                            if cat["empty_streak"] >= 2:
                                cat["exhausted"] = True
                            # Yield immediately to the next category instead of scanning consecutive empty pages
                            break

                    if not cat["buffer"]:
                        break

                    url, pid = cat["buffer"].pop(0)
                    if pid not in self.seen_ids:
                        self.seen_ids.add(pid)
                        batch.append((url, pid))
                        taken += 1
                        progressed = True

                self.cursor = (idx + 1) % n_slugs

            if not progressed:
                break
        return batch


def _get_worker_client() -> httpx.Client:
    client = getattr(_thread_local, "client", None)
    if client is None:
        client = httpx.Client(headers=HEADERS, follow_redirects=True, timeout=15.0)
        _thread_local.client = client
        with _clients_lock:
            _thread_clients.append(client)
    return client


def _close_worker_clients() -> None:
    with _clients_lock:
        for client in _thread_clients:
            try:
                client.close()
            except Exception:
                pass
        _thread_clients.clear()


def fetch_and_parse(url: str, pid: str, delay: float) -> dict[str, Any] | None:
    if delay > 0:
        time.sleep(delay)
    client = _get_worker_client()
    for attempt in range(2):
        try:
            resp = client.get(url)
            if resp.status_code == 200:
                return parse_product_page(resp.text, url, pid)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                time.sleep(1.0)
                continue
            return None
        except httpx.HTTPError:
            if attempt == 0:
                time.sleep(0.5)
                continue
            return None
    return None


def load_existing_rows(output_path: Path) -> tuple[list[dict[str, Any]], set[str], set[str]]:
    if not output_path.exists():
        return [], set(), set()

    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    unique_models: set[str] = set()
    with output_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            pid = str(row.get("product_id", "")).strip()
            if not pid or pid in seen_ids:
                continue
            if not row.get("model_group_id"):
                row["model_group_id"] = compute_model_group_id(
                    row.get("name", ""), row.get("category_path", "")
                )
            if "sizes" not in row:
                row["sizes"] = "[]"
            row["color"] = resolve_color(row.get("color"), row.get("product_url"))
            seen_ids.add(pid)
            unique_models.add(row["model_group_id"])
            rows.append({col: row.get(col, "") for col in VARIANT_CSV_COLUMNS})

    return rows, seen_ids, unique_models


def write_csv(rows: list[dict[str, Any]], columns: list[str], output_path: Path) -> None:
    """Atomically write rows to CSV via a temporary file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".csv.tmp")
    with tmp_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    tmp_path.replace(output_path)


def build_models_csv(rows: list[dict[str, Any]], models_path: Path) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[row["model_group_id"]].append(row)

    model_rows: list[dict[str, Any]] = []
    for mgid, variants in grouped.items():
        rep = variants[0]
        colors: list[str] = []
        color_options: list[dict[str, Any]] = []
        for v in variants:
            color = v["color"] or "Bilinmeyen"
            if color not in colors:
                colors.append(color)
            color_options.append({
                "color": color,
                "product_id": v["product_id"],
                "price": v["price"],
                "sizes": json.loads(v["sizes"]) if v["sizes"] else [],
                "images": json.loads(v["images"]) if v["images"] else [],
                "product_url": v["product_url"],
            })

        model_rows.append({
            "model_group_id": mgid,
            "representative_product_id": rep["product_id"],
            "name": rep["name"],
            "brand": rep["brand"],
            "gender": rep["gender"],
            "category_path": rep["category_path"],
            "description": rep["description"],
            "fabric": rep["fabric"],
            "attributes": rep["attributes"],
            "variant_count": len(variants),
            "colors": json.dumps(colors, ensure_ascii=False),
            "color_options": json.dumps(color_options, ensure_ascii=False),
        })

    write_csv(model_rows, MODEL_CSV_COLUMNS, models_path)
    return model_rows


def run_scrape(
    target_models: int = 1000,
    variants_path: Path = DEFAULT_VARIANTS_CSV,
    models_path: Path = DEFAULT_MODELS_CSV,
    categories: list[str] | None = None,
    workers: int = 6,
    delay: float = 0.25,
    no_resume: bool = False,
    extra_seen_ids: set[str] | None = None,
    stop_event: threading.Event | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    use_console_progress: bool = True,
    source: str = "sitemap",
    url_keywords: list[str] | None = None,
    refresh_sitemap: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run the Koton scraper and save variant/model CSV files."""
    cat_weights = {slug: 1 for slug in categories} if categories else CATEGORY_WEIGHTS
    state_path = variants_path.with_suffix(".state.json")

    if no_resume:
        rows, seen_ids, unique_models = [], set(), set()
        if state_path.exists():
            state_path.unlink()
    else:
        rows, seen_ids, unique_models = load_existing_rows(variants_path)

    if extra_seen_ids:
        before = len(seen_ids)
        seen_ids.update(extra_seen_ids)
        if use_console_progress:
            console.print(f"[cyan]Seeded {len(seen_ids) - before} existing product IDs from DB to skip.[/cyan]")

    if rows and use_console_progress:
        console.print(f"[cyan]Resumed {len(rows)} variants ({len(unique_models)} unique models) from CSV.[/cyan]")

    if use_console_progress:
        console.print(
            f"[bold]Target:[/bold] {target_models} unique models | "
            f"[bold]Categories:[/bold] {len(cat_weights)} | "
            f"[bold]Workers:[/bold] {workers} | [bold]Delay:[/bold] {delay}s"
        )

    def emit(status: str) -> None:
        if on_progress:
            on_progress(len(unique_models), target_models, status)

    emit("starting")
    interrupted = False
    stopped_by_user = False
    stream: WeightedCategoryStream | SitemapUrlStream | None = None
    model_rows: list[dict[str, Any]] = []

    progress: Progress | None = None
    task_id: Any = None
    if use_console_progress:
        progress = Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            TextColumn("[dim]{task.fields[status]}[/dim]"),
            console=console,
        )
        progress.start()
        task_id = progress.add_task(
            "Unique models",
            total=target_models,
            completed=min(len(unique_models), target_models),
            status="starting",
        )

    def set_status(msg: str) -> None:
        if progress is not None and task_id is not None:
            progress.update(task_id, status=msg)
        emit(msg)

    try:
        with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=15.0) as list_client:
            if source == "sitemap":
                all_urls = fetch_sitemap_product_urls(
                    list_client,
                    refresh=refresh_sitemap,
                    on_status=set_status,
                )
                stream = SitemapUrlStream(
                    all_urls=all_urls,
                    seen_ids=seen_ids,
                    keywords=url_keywords,
                    stop_event=stop_event,
                )
                set_status(f"sitemap ready: {stream.remaining()} new product URLs")
            else:
                stream = WeightedCategoryStream(
                    list_client,
                    cat_weights,
                    seen_ids,
                    delay,
                    state_path=state_path,
                    on_status=set_status,
                    stop_event=stop_event,
                )
            unsaved_count = 0
            pool = ThreadPoolExecutor(max_workers=workers)
            try:
                while len(unique_models) < target_models and stream.has_active_categories():
                    if stop_event and stop_event.is_set():
                        stopped_by_user = True
                        break
                    remaining = target_models - len(unique_models)
                    batch_size = min(max(workers * 3, 24), max(24, remaining * 2))
                    set_status("collecting category links...")
                    batch = stream.next_batch(batch_size)
                    if not batch:
                        if stop_event and stop_event.is_set():
                            stopped_by_user = True
                        break

                    set_status(f"fetching {len(batch)} product pages...")
                    futures = {
                        pool.submit(fetch_and_parse, url, pid, delay): (url, pid)
                        for url, pid in batch
                    }
                    for fut in as_completed(futures):
                        if stop_event and stop_event.is_set():
                            stopped_by_user = True
                            break
                        parsed = fut.result()
                        if not parsed:
                            continue
                        rows.append(parsed)
                        unsaved_count += 1
                        if parsed["model_group_id"] not in unique_models:
                            unique_models.add(parsed["model_group_id"])
                            if progress is not None and task_id is not None:
                                progress.update(task_id, advance=1)
                            emit(f"{len(rows)} variants collected")

                    if unsaved_count >= 50:
                        write_csv(rows, VARIANT_CSV_COLUMNS, variants_path)
                        stream.save_state()
                        unsaved_count = 0
                    if stopped_by_user:
                        break
            except KeyboardInterrupt:
                interrupted = True
                if use_console_progress:
                    console.print("\n[yellow]Interrupted (Ctrl+C). Saving collected data...[/yellow]")
                pool.shutdown(wait=False, cancel_futures=True)
            else:
                pool.shutdown(wait=not stopped_by_user, cancel_futures=stopped_by_user)
    finally:
        if progress is not None:
            progress.stop()
        _close_worker_clients()
        if stream is not None:
            stream.save_state()
        if rows:
            write_csv(rows, VARIANT_CSV_COLUMNS, variants_path)
            model_rows = build_models_csv(rows, models_path)

    if stopped_by_user:
        emit(f"Stopped & saved: {len(rows)} variants | {len(model_rows)} unique models")
    elif not interrupted:
        emit(f"Completed: {len(rows)} variants | {len(model_rows)} unique models")
        if use_console_progress:
            cat_counts = Counter(r["category_path"] or "Unknown" for r in model_rows)
            console.print(
                f"[green]Scrape finished:[/green] {len(rows)} variants | {len(model_rows)} unique models"
            )
            console.print(f"  Variants CSV: {variants_path}")
            console.print(f"  Models CSV  : {models_path}")
            console.print(f"  Top 10 categories: {dict(cat_counts.most_common(10))}")

    return rows, model_rows


"""Build PickWise production-aligned, Koton-catalog-grounded LLM benchmark suites.

Loads exact system prompts from Assistant.API (pure string modules, zero external deps),
reads real Koton product/variant records from catalog-ingestor/data/koton_products.csv,
removes legacy/unused suite JSONs, and writes 4 clean suites (64 cases total, 20 smoke).
"""

from __future__ import annotations

import collections
import csv
import importlib.util
import json
import re
from pathlib import Path
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parent.parent
SUITES_DIR = BENCH_DIR / "suites"
PROMPTS_DIR = REPO_ROOT / "src" / "Services" / "AI" / "Assistant.API" / "app" / "prompts"
CATALOG_CSV = REPO_ROOT / "catalog-ingestor" / "data" / "koton_products.csv"

LEGACY_SUITE_FILES = [
    "tool_calling.json",
    "turkish_ecomm.json",
    "structured_routing.json",
    "reasoning_grounding.json",
    "supervisor_routing.json",
    "speed_efficiency.json",
    "turkish_ecomm_nlu.json",
]

_REDUNDANT_ATTR_KEYS = {
    "dış",
    "dis",
    "kumaş",
    "kumas",
    "astar",
    "model bilgileri",
    "indigo ürün kullanım bilgisi",
}
_ADULT_ROOTS = {"kadın", "kadin", "erkek"}


def _norm_key(key: str) -> str:
    return key.replace("İ", "i").replace("I", "ı").lower().strip()


def _clean_attributes(attrs: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(attrs, dict) or not attrs:
        return None
    cleaned = {
        k: v
        for k, v in attrs.items()
        if _norm_key(str(k)) not in _REDUNDANT_ATTR_KEYS and v not in (None, "", [], {})
    }
    return cleaned or None


def _leaf_category(category_path: str | None) -> str | None:
    if not category_path:
        return None
    return str(category_path).split(">")[-1].strip() or None


def _resolve_fabric(row: dict[str, str], attrs: dict[str, Any] | None) -> str | None:
    fabric = (row.get("fabric") or "").strip()
    if fabric:
        return fabric
    if isinstance(attrs, dict):
        fallback = attrs.get("Kumaş") or attrs.get("Dış")
        if fallback:
            text = str(fallback).strip()
            if text:
                return text
    return None


def _load_prompt_const(filename: str, const_name: str) -> str:
    path = PROMPTS_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"Prompt dosyası bulunamadı: {path}")
    spec = importlib.util.spec_from_file_location(f"pickwise_prompt_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Prompt modülü yüklenemedi: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    value = getattr(module, const_name, None)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{const_name} bulunamadı veya boş: {path}")
    return value.strip()


def _parse_json_field(raw: str, default: Any) -> Any:
    text = (raw or "").strip()
    if not text:
        return default
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return default


def _parse_price(raw: str) -> float:
    return round(float(str(raw).strip()), 2)


def _format_category(category_path: str) -> str:
    return (category_path or "").strip()


class KotonCatalog:
    """Zero-dependency helper indexing koton_products.csv for grounded benchmark fixtures."""

    def __init__(self, csv_path: Path) -> None:
        if not csv_path.exists():
            raise FileNotFoundError(f"Koton katalog CSV bulunamadı: {csv_path}")
        with csv_path.open(encoding="utf-8") as fh:
            self.rows: list[dict[str, str]] = list(csv.DictReader(fh))
        required_cols = {"product_id", "model_group_id", "name", "gender", "color", "price", "availability", "category_path", "sizes"}
        if not self.rows or not required_cols.issubset(self.rows[0].keys()):
            raise ValueError(f"CSV beklenen kolonları içermiyor: {required_cols}")

        self.by_id: dict[str, dict[str, str]] = {}
        self.by_group: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
        color_counts: collections.Counter[str] = collections.Counter()
        category_set: dict[str, str] = {}

        for row in self.rows:
            pid = str(row["product_id"]).strip()
            self.by_id[pid] = row
            gid = str(row.get("model_group_id") or "").strip()
            if gid:
                self.by_group[gid].append(row)
            color = str(row.get("color") or "").strip()
            if color:
                color_counts[color] += 1
            cat_path = str(row.get("category_path") or "").strip()
            if cat_path:
                root = _norm_key(cat_path.split(">")[0])
                leaf = _leaf_category(cat_path)
                if root in _ADULT_ROOTS and leaf:
                    category_set.setdefault(_norm_key(leaf), leaf)

        self.colors: list[str] = [c for c, cnt in color_counts.most_common() if cnt >= 50]
        self.colors_line: str = f"Renkler: {', '.join(self.colors)}"
        self.categories: list[str] = sorted(category_set.values())
        self.categories_line: str = f"Kategoriler: {', '.join(self.categories)}"

    def row(self, product_id: str) -> dict[str, str]:
        pid = str(product_id).strip()
        if pid not in self.by_id:
            raise KeyError(f"Koton CSV içinde product_id bulunamadı: {pid}")
        return self.by_id[pid]

    def price(self, product_id: str) -> float:
        return _parse_price(self.row(product_id)["price"])

    def compact_product(self, product_id: str) -> dict[str, Any]:
        """Mirror Assistant.API app/helpers/product_formatter.py compact_product."""
        r = self.row(product_id)
        sizes = _parse_json_field(r.get("sizes", ""), [])
        attrs = _parse_json_field(r.get("attributes", ""), {})
        color = (r.get("color") or "").strip() or None
        compact = {
            "id": str(r["product_id"]).strip(),
            "name": (r.get("name") or "").strip(),
            "gender": (r.get("gender") or "").strip(),
            "category": _leaf_category(r.get("category_path", "")),
            "price": _parse_price(r["price"]),
            "color": color,
            "sizes": sizes or None,
            "fabric": _resolve_fabric(r, attrs),
            "attributes": _clean_attributes(attrs),
        }
        return {k: v for k, v in compact.items() if v not in (None, [], {}, "")}

    def compact_product_details(self, primary_product_id: str, variant_ids: list[str] | None = None) -> dict[str, Any]:
        """Mirror Assistant.API app/helpers/product_formatter.py compact_product_details."""
        primary = self.row(primary_product_id)
        if variant_ids is not None:
            group_rows = [self.row(vid) for vid in variant_ids]
        else:
            gid = (primary.get("model_group_id") or "").strip()
            group_rows = self.by_group.get(gid) or [primary]

        description = (primary.get("description") or "").strip()
        if len(description) > 240:
            description = description[:237].rstrip() + "..."

        compact_variants: list[dict[str, Any]] = []
        for vr in group_rows:
            raw_variant = {
                "productId": str(vr["product_id"]).strip(),
                "color": (vr.get("color") or "").strip() or None,
                "price": _parse_price(vr["price"]),
                "availability": (vr.get("availability") or "").strip() or None,
                "sizes": _parse_json_field(vr.get("sizes", ""), []),
            }
            cleaned = {k: v for k, v in raw_variant.items() if v not in (None, [], "")}
            if cleaned:
                compact_variants.append(cleaned)

        attrs = _parse_json_field(primary.get("attributes", ""), {})
        compact = {
            "id": str(primary["product_id"]).strip(),
            "modelGroupId": (primary.get("model_group_id") or "").strip() or None,
            "name": (primary.get("name") or "").strip(),
            "gender": (primary.get("gender") or "").strip(),
            "category": _leaf_category(primary.get("category_path", "")),
            "fabric": _resolve_fabric(primary, attrs),
            "description": description or None,
            "attributes": _clean_attributes(attrs),
            "variants": compact_variants,
        }
        return {k: v for k, v in compact.items() if v not in (None, [], {}, "")}


# Exact OpenAI function-calling schemas mirroring Assistant.API search_tools.py
SEARCH_PRODUCTS_TOOL = {
    "type": "function",
    "function": {
        "name": "search_products",
        "description": "Katalogda ürün arar.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Ürünü tanımlayan, istediğin ürünü bulmanı sağlayacak query. stil veya kumaş metni (cinsiyet, beden, fiyat ekleme).",
                },
                "search_mode": {
                    "type": "string",
                    "enum": ["balanced", "exact", "semantic"],
                    "description": 'Teknik kumaş/kesim için "exact", stil/ortam için "semantic", genel için "balanced".',
                },
                "category": {
                    "type": "string",
                    "description": "Katalog kategorilerinden eşleşen ad.",
                },
                "colors": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Katalog renklerinden eşleşen renkler.",
                },
                "gender": {
                    "type": "string",
                    "enum": ["Kadın", "Erkek"],
                    "description": 'Yalnızca kullanıcı belirttiyse "Kadın" veya "Erkek".',
                },
                "size": {
                    "type": "string",
                    "description": "Yalnızca kullanıcı belirttiyse beden/numara.",
                },
                "min_price": {
                    "type": "number",
                    "description": "Alt fiyat (TL).",
                },
                "max_price": {
                    "type": "number",
                    "description": "Üst fiyat (TL).",
                },
            },
            "required": ["query"],
        },
    },
}

GET_PRODUCT_DETAILS_TOOL = {
    "type": "function",
    "function": {
        "name": "get_product_details",
        "description": "Ürünün renk varyantlarını, bedenlerini, fiyatını ve stoğunu getirir.",
        "parameters": {
            "type": "object",
            "properties": {
                "product_id": {
                    "type": "string",
                    "description": "Ürün ID'si.",
                }
            },
            "required": ["product_id"],
        },
    },
}


def _asst_tool_call(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(arguments, ensure_ascii=False),
                },
            }
        ],
    }


def _asst_multi_tool_calls(calls: list[tuple[str, str, dict[str, Any]]]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": cid,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(args, ensure_ascii=False),
                },
            }
            for cid, name, args in calls
        ],
    }


def _tool_msg(call_id: str, name: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": "tool",
        "tool_call_id": call_id,
        "name": name,
        "content": json.dumps(payload, ensure_ascii=False),
    }


def _worker_ctx(colors_line: str, instruction: str | None = None, vision_analysis: str | None = None) -> str:
    parts: list[str] = []
    if instruction:
        parts.append(instruction)
    if vision_analysis:
        parts.append(f"[Kullanıcının bu mesajla yüklediği görselin analizi:\n{vision_analysis}\n]")
    return "\n\n".join(parts)


def build_shopping_decisions_suite(shopping_prompt: str, catalog: KotonCatalog) -> dict[str, Any]:
    tools = [SEARCH_PRODUCTS_TOOL, GET_PRODUCT_DETAILS_TOOL]
    colors = catalog.colors
    c_line = catalog.colors_line
    mode_wl = ["balanced", "exact", "semantic"]

    vision_shirt = (
        "Görselde erkek, lacivert renkli, slim fit kesim, uzun kollu, düğmeli klasik yaka "
        "pamuklu keten karışımlı gömlek görünüyor. Yazlık ve ofis/günlük kullanıma uygun sade bir parça."
    )
    vision_skirt = (
        "Görselde kadın, haki renkli, kemerli, cepli ve yırtmaçlı rahat kalıp pamuklu kalem etek yer alıyor. "
        "Orta boy silüetiyle hem ofis hem şehir stiline uygun."
    )
    vision_blazer = (
        "Görselde kadın, siyah renkli, düğmeli geniş yaka, uzun kollu crop blazer ceket bulunuyor. "
        "Kumaşı elastan karışımlı polyester dokulu, modern ve resmi/akıllı-günlük çizgide."
    )

    cases = [
        # --- EASY (4) ---
        {
            "id": "shp_easy_single_search",
            "title": "Tekil Ürün Arama Kararı",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["decision", "search"],
            "system_prompt": shopping_prompt,
            "prompt": f"Erkek siyah slim fit gömlek arıyorum.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "gender", "colors"],
                "arg_values": {"gender": "Erkek"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": mode_wl},
                "arg_contains_any": {"query": ["gömlek"], "colors": ["Siyah"]},
            },
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "shp_easy_greeting_direct",
            "title": "Selamlama (Araç Çağrılmamalı)",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["decision", "direct", "anti_tool"],
            "system_prompt": shopping_prompt,
            "prompt": f"Selam, PickWise'da bana nasıl yardımcı olabilirsin?\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "max_words": 80,
            "temperature": 0.0,
            "max_tokens": 200,
            "stream": True,
            "judge_rubric": "Araç çağırmadan samimi, kısa ve doğal Türkçe ile asistanın yeteneklerini (ürün arama, varyant/stok kontrolü, görsel analiz, kombin önerisi) anlatmalı.",
        },
        {
            "id": "shp_easy_full_outfit_multi_call",
            "title": "Kombin İsteğinde Çoklu Arama Kararı",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["decision", "outfit", "multi_tool_call"],
            "system_prompt": shopping_prompt,
            "prompt": f"Ofis için şık bir kadın kombini önerir misin: üst, pantolon ve dış giyim.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Kadın"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": mode_wl},
            },
            "temperature": 0.0,
            "max_tokens": 420,
            "stream": True,
        },
        {
            "id": "shp_easy_thanks_direct",
            "title": "Teşekkür Mesajı (Araç Çağrılmamalı)",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["decision", "direct", "anti_tool"],
            "system_prompt": shopping_prompt,
            "prompt": f"Çok teşekkür ederim, harika önerilerdi!\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "max_words": 50,
            "temperature": 0.0,
            "max_tokens": 120,
            "stream": True,
        },
        # --- MEDIUM (7) ---
        {
            "id": "shp_med_vague_direct",
            "title": "Sıfır İpuçlu Belirsiz İstek (Araçsız Netleştirme)",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["decision", "direct", "clarification"],
            "system_prompt": shopping_prompt,
            "prompt": f"Bana bir şey öner.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "max_words": 75,
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
            "judge_rubric": "Araç çağırmadan kullanıcıdan ne tür ürün, cinsiyet, ortam veya bütçe aradığını nazikçe sormalı.",
        },
        {
            "id": "shp_med_gift_semantic_search",
            "title": "Hediye Keşfinde search_products + Semantik Arama",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["decision", "search", "gift", "search_mode"],
            "system_prompt": shopping_prompt,
            "prompt": f"Babam için 1500 TL civarı kışlık sıcak tutacak bir hediye arıyorum.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "gender"],
                "arg_values": {"gender": "Erkek"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": mode_wl},
                "arg_contains_any": {"search_mode": ["semantic", "balanced"]},
            },
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "shp_med_followup_color_details",
            "title": "Çok Turlu Renk Takibinde get_product_details Seçimi",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["decision", "multi_turn", "variant_followup", "id_propagation"],
            "system_prompt": shopping_prompt,
            "messages": [
                {"role": "user", "content": "Kadın balaklava bere arıyorum."},
                {
                    "role": "assistant",
                    "content": "Kışlık olarak sıcak tutan Saç Örgü Dokulu Balaklava Bere (Kahve, 599.99 TL) tam sana göre.\n[PRODUCT_IDS: 4171506]",
                },
                {"role": "user", "content": f"Bunun ekru rengi var mı?\n\n{_worker_ctx(c_line)}"},
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "get_product_details",
                "required_args": ["product_id"],
                "arg_values": {"product_id": "4171506"},
            },
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "shp_med_followup_size_details",
            "title": "Çok Turlu Beden/Stok Kontrolünde get_product_details",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["decision", "multi_turn", "variant_followup", "id_propagation"],
            "system_prompt": shopping_prompt,
            "messages": [
                {"role": "user", "content": "Erkek basic şardonlu sweatshirt önerir misin?"},
                {
                    "role": "assistant",
                    "content": "Pamuklu Uzun Kollu Şardonlu Bisiklet Yaka Erkek Basic Sweatshirt (Siyah, 999.99 TL) iyi bir seçenek.\n[PRODUCT_IDS: 4155206]",
                },
                {"role": "user", "content": f"Bu ürünün 3XL bedeni stokta kalmış mı?\n\n{_worker_ctx(c_line)}"},
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "get_product_details",
                "required_args": ["product_id"],
                "arg_values": {"product_id": "4155206"},
            },
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "shp_med_vision_to_search",
            "title": "Görsel Analiz Sonrası Renk Değiştirerek Arama",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["decision", "vision_chain", "search"],
            "system_prompt": shopping_prompt,
            "prompt": f"Bunun beyaz olanını bulabilir misin?\n\n{_worker_ctx(c_line, vision_analysis=vision_shirt)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "gender", "colors"],
                "arg_values": {"gender": "Erkek"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": mode_wl},
                "arg_contains_any": {"query": ["gömlek"], "colors": ["Beyaz", "Ekru"]},
            },
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "shp_med_vision_to_outfit",
            "title": "Görsel Analiz Sonrası Tamamlayıcı Kombin Aramaları",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["decision", "vision_chain", "outfit", "multi_tool_call"],
            "system_prompt": shopping_prompt,
            "prompt": f"Bunun üstüne ofis için old-money tarzda tamamlayıcı üst ve dış giyim öner.\n\n{_worker_ctx(c_line, vision_analysis=vision_skirt)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Kadın"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": mode_wl},
                "arg_not_contains": {"query": ["kalem etek"]},
            },
            "temperature": 0.0,
            "max_tokens": 420,
            "stream": True,
        },
        {
            "id": "shp_med_complement_outfit",
            "title": "Pantolon Üstüne Çoklu Tamamlayıcı Çağrı",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["decision", "outfit", "multi_tool_call"],
            "system_prompt": shopping_prompt,
            "prompt": f"Erkek lacivert kadife pantolonum var, üstüne kazak ve dış giyim olarak ceket veya mont öner.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Erkek"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": mode_wl},
            },
            "temperature": 0.0,
            "max_tokens": 420,
            "stream": True,
        },
        # --- HARD (5) ---
        {
            "id": "shp_hard_typo_followup_beanie",
            "title": "Yazım Hatalı Renk Takibinde Doğru Araç ('girisi' → 4171222)",
            "difficulty": "hard",
            "tier": "smoke",
            "tags": ["decision", "multi_turn", "typo", "id_propagation", "anti_hallucination"],
            "system_prompt": shopping_prompt,
            "messages": [
                {"role": "user", "content": "Kadın ponponlu balaklava bere bakıyorum."},
                {
                    "role": "assistant",
                    "content": "Ekru renkli Ponponlu Saç Örgüsü Dokulu Balaklava Bere (699.99 TL) tam istediğin gibi.\n[PRODUCT_IDS: 4171222]",
                },
                {"role": "user", "content": f"bunun girisi var mı\n\n{_worker_ctx(c_line)}"},
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "get_product_details",
                "required_args": ["product_id"],
                "arg_values": {"product_id": "4171222"},
            },
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "shp_hard_fabric_followup_no_guess",
            "title": "Kumaş & Stok Sorusunda Tahmin Etmeyip get_product_details",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["decision", "multi_turn", "id_propagation", "anti_hallucination"],
            "system_prompt": shopping_prompt,
            "messages": [
                {"role": "user", "content": "Kruvaze blazer ceket öner."},
                {
                    "role": "assistant",
                    "content": "Ekru renkli Uzun Kollu Düğmeli Cep Detaylı Kruvaze Yaka Blazer Ceket (3499.99 TL) şık bir alternatif.\n[PRODUCT_IDS: 4104873]",
                },
                {"role": "user", "content": f"İç astarı ve kumaş oranı tam olarak ne, bir de laciverti stokta mı?\n\n{_worker_ctx(c_line)}"},
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "get_product_details",
                "required_args": ["product_id"],
                "arg_values": {"product_id": "4104873"},
            },
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "shp_hard_vision_qa_only_direct",
            "title": "Görsel Analiz Sonrası Sadece Bilgi Sorusu (Araçsız)",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["decision", "vision_chain", "direct", "anti_tool"],
            "system_prompt": shopping_prompt,
            "prompt": f"Bu görseldeki ceketin kumaşı ve kesimi nedir? Sadece analiz sonucunu söyle.\n\n{_worker_ctx(c_line, vision_analysis=vision_blazer)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "must_contain_all_groups": [["elastan", "polyester"], ["crop", "geniş yaka"]],
            "max_words": 80,
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "shp_hard_exact_mode_technical_query",
            "title": "Teknik Kumaş/Kesim Sorusunda exact Arama Modu",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["decision", "search", "search_mode"],
            "system_prompt": shopping_prompt,
            "prompt": f"Erkek üç iplik şardonlu fermuarlı kapüşonlu sweatshirt\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "search_mode", "gender"],
                "arg_values": {"gender": "Erkek", "search_mode": "exact"},
                "arg_contains_any": {"query": ["şardonlu", "sweatshirt"]},
            },
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "shp_hard_topic_switch_multi_turn",
            "title": "Konu Değişiminde Eski ID'ye get_product_details Çağırmama",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["decision", "multi_turn", "topic_switch", "multi_tool_call"],
            "system_prompt": shopping_prompt,
            "messages": [
                {"role": "user", "content": "Kadın ekru blazer ceket var mı?"},
                {
                    "role": "assistant",
                    "content": "Ekru Kruvaze Yaka Blazer Ceket (3499.99 TL) harika bir seçenek.\n[PRODUCT_IDS: 4104873]",
                },
                {"role": "user", "content": f"Boşver blazerı, erkek arkadaşım için hafta sonu rahat bir kombin çıkar: üst ve pantolon.\n\n{_worker_ctx(c_line)}"},
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Erkek"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": mode_wl},
                "arg_not_contains": {"query": ["blazer", "4104873"]},
            },
            "temperature": 0.0,
            "max_tokens": 420,
            "stream": True,
        },
        {
            "id": "shp_hard_shown_products_similar",
            "title": "[Gösterilen ürünler] Üzerinden Benzer Ürün Arama",
            "difficulty": "hard",
            "tier": "smoke",
            "tags": ["decision", "multi_turn", "shown_products", "similar"],
            "system_prompt": shopping_prompt,
            "messages": [
                {"role": "user", "content": "Erkek ekru triko kazak arıyorum."},
                {
                    "role": "assistant",
                    "content": (
                        "Sana Ekru Regular Fit Düğmeli Polo Yaka Triko Kazak (1699.99 TL) modelini öneriyorum.\n"
                        "[PRODUCT_IDS: 4158277]\n"
                        "[Gösterilen ürünler:\n"
                        "- 4158277 | Regular Fit Düğmeli Polo Yaka Triko Kazak | Erkek | Kazak & Süveter | Ekru | 1699.99 TL | Dış: %49 AKRİLİK, %31 PAMUK, %20 POLYESTER\n"
                        "]"
                    ),
                },
                {"role": "user", "content": "En son attığın kazağın benzerini önerir misin?"},
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "arg_values": {"gender": "Erkek"},
                "arg_contains_any": {"query": ["kazak", "triko", "polo"]},
                "arg_not_contains": {"query": ["4158277"]},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": mode_wl},
            },
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "shp_hard_vision_have_this_exact",
            "title": "Görsel Handoff Regresyonu ('elinde bu sweathirtten var mı?')",
            "difficulty": "hard",
            "tier": "smoke",
            "tags": ["decision", "vision_handoff", "regression"],
            "system_prompt": shopping_prompt,
            "prompt": (
                "elinde bu sweathirtten var mı?\n\n"
                "[Kullanıcının bu mesajla yüklediği görselin analizi:\n"
                "1. **Ürün Türü & Cinsiyet:** Kadın yarım fermuarlı sweatshirt (half-zip)\n"
                "2. **Renk & Desen:** Canlı kırmızı, düz renk\n"
                "3. **Kesim, Kalıp & Detaylar:** Yarım fermuarlı, dik yaka, rahat kalıp\n"
                "]"
            ),
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "gender"],
                "arg_values": {"gender": "Kadın"},
                "arg_contains_any": {"query": ["sweatshirt", "fermuar", "half-zip"]},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": mode_wl},
            },
            "must_not_contain": [
                "görsel paylaşmadın",
                "fotoğraf yükle",
                "görsel yükle",
            ],
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
    ]

    return {
        "id": "shopping_tool_decisions",
        "order": 1,
        "name": "Alışveriş Araç & Yanıt Kararı",
        "description": "Gerçek SHOPPING_SYSTEM_PROMPT ile araç çağırma/çağırmama, search_products vs get_product_details, çok turlu ID taşıma, typo ve görsel sonrası karar doğruluğu.",
        "target_route": "fast",
        "agent_role": "shopping_decision",
        "cases": cases,
    }


def build_search_tool_suite(search_prompt: str, catalog: KotonCatalog) -> dict[str, Any]:
    tools = [SEARCH_PRODUCTS_TOOL, GET_PRODUCT_DETAILS_TOOL]
    colors = catalog.colors
    c_line = catalog.colors_line

    cases = [
        # --- EASY (4) ---
        {
            "id": "srch_easy_basic_filters",
            "title": "Çoklu SQL Filtre Çıkarma (Mont)",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["tool_calling", "filters", "color_grounding"],
            "system_prompt": search_prompt,
            "prompt": f"1500 TL altı erkek siyah XL mont\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "colors", "gender", "size", "max_price"],
                "arg_values": {"gender": "Erkek", "size": "XL"},
                "arg_max": {"max_price": 1500},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Siyah"], "query": ["mont"]},
            },
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        {
            "id": "srch_easy_women_dress_price",
            "title": "Kadın Bordo Elbise + Maks Fiyat",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["tool_calling", "filters", "color_grounding"],
            "system_prompt": search_prompt,
            "prompt": f"2000 TL'yi geçmeyen bordo kadın abiye elbise\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "colors", "gender", "max_price"],
                "arg_values": {"gender": "Kadın"},
                "arg_max": {"max_price": 2000},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Bordo"], "query": ["elbise"]},
            },
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        {
            "id": "srch_easy_product_details_direct",
            "title": "Doğrudan Ürün Detay & Stok Sorgusu",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["tool_calling", "variant_lookup"],
            "system_prompt": search_prompt,
            "prompt": f"{_worker_ctx(c_line, '4104873 ID’li Ekru Kruvaze Blazer Ceket ürününün kumaşını ve lacivert varyant stoğunu kontrol et.')}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "get_product_details",
                "required_args": ["product_id"],
                "arg_values": {"product_id": "4104873"},
            },
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "srch_easy_price_range",
            "title": "Alt ve Üst Fiyat Aralığı",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["tool_calling", "filters", "price_range"],
            "system_prompt": search_prompt,
            "prompt": f"800 TL ile 1800 TL arası kadın etek\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "gender", "min_price", "max_price"],
                "arg_values": {"gender": "Kadın"},
                "arg_min": {"min_price": 800},
                "arg_max": {"max_price": 1800},
                "forbidden_args": ["colors"],
                "arg_contains_any": {"query": ["etek"]},
            },
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        # --- MEDIUM (7) ---
        {
            "id": "srch_med_no_invented_filters",
            "title": "Semantic Mod & Belirtilmeyen Filtreyi Uydurmama",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["tool_calling", "anti_hallucination", "forbidden_args", "search_mode"],
            "system_prompt": search_prompt,
            "prompt": f"Sonbaharda ofiste old-money havası verecek, şık ve zamansız kadın dış giyim\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "search_mode", "gender"],
                "arg_values": {"gender": "Kadın", "search_mode": "semantic"},
                "forbidden_args": ["size", "colors", "min_price", "max_price"],
                "arg_contains_any": {"query": ["dış giyim", "kaban", "ceket", "blazer", "trençkot", "mont", "old-money"]},
            },
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "srch_med_color_map_anthracite",
            "title": "Yakın Renk Eşleme ('koyu füme' → Whitelist)",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["tool_calling", "color_grounding"],
            "system_prompt": search_prompt,
            "prompt": f"Koyu füme erkek triko kazak arıyorum\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "colors", "gender"],
                "arg_values": {"gender": "Erkek"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Antrasit", "Gri", "Siyah"], "query": ["kazak", "triko"]},
            },
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "srch_med_color_map_beige",
            "title": "Katalog Dışı Rengi Eşleme ('krem/bej' → Ekru/Vizon)",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["tool_calling", "color_grounding", "hard_color"],
            "system_prompt": search_prompt,
            "prompt": f"Kadın krem veya bej trençkot bakıyorum\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "colors", "gender"],
                "arg_values": {"gender": "Kadın"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Ekru", "Vizon", "Beyaz"], "query": ["trençkot"]},
            },
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        {
            "id": "srch_med_multi_turn_variant_check",
            "title": "Çok Turlu Varyant Kontrolünde Doğru Araç",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["tool_calling", "multi_turn", "variant_lookup"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": "Kadın balaklava bere arıyorum."},
                {
                    "role": "assistant",
                    "content": "Saç Örgü Dokulu Balaklava Bere (Kahve, 599.99 TL) tam istediğin tarzda.\n[PRODUCT_IDS: 4171506]",
                },
                {
                    "role": "user",
                    "content": f"Bunun ekru rengi var mı?\n\n{_worker_ctx(c_line, '4171506 ID’li Saç Örgü Dokulu Balaklava Bere ürününün ekru renk varyantını kontrol et.')}",
                },
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "get_product_details",
                "required_args": ["product_id"],
                "arg_values": {"product_id": "4171506"},
            },
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "srch_med_numeric_size",
            "title": "Exact Mod & Sayısal Beden Çıkarma (38 Beden Tüvit Blazer)",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["tool_calling", "filters", "numeric_size", "search_mode"],
            "system_prompt": search_prompt,
            "prompt": f"Kadın kruvaze yaka tüvit blazer ceket, 38 beden, lacivert\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "search_mode", "colors", "gender", "size"],
                "arg_values": {"gender": "Kadın", "size": "38", "search_mode": "exact"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Lacivert"], "query": ["blazer", "tüvit", "kruvaze"]},
            },
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        {
            "id": "srch_med_one_size_bag",
            "title": "Tek Beden Çanta Sorgusu",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["tool_calling", "filters", "color_grounding"],
            "system_prompt": search_prompt,
            "prompt": f"Süet görünümlü kahverengi kadın omuz çantası, 1700 TL altı\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "colors", "gender", "max_price"],
                "arg_values": {"gender": "Kadın"},
                "arg_max": {"max_price": 1700},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Kahve", "Taba"], "query": ["çanta"]},
            },
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        {
            "id": "srch_med_slang_typo_sweatshirt",
            "title": "Argo/Typo Türkçe Sorgudan Temiz Filtre",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["tool_calling", "slang", "typo"],
            "system_prompt": search_prompt,
            "prompt": f"kanka bana şöyle şardonlu haki bi sweat bulsana erkek 1300ü geçmesin l beden\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "colors", "gender", "size", "max_price"],
                "arg_values": {"gender": "Erkek", "size": "L"},
                "arg_max": {"max_price": 1300},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Haki", "Yeşil"], "query": ["sweat"]},
            },
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        # --- HARD (5) ---
        {
            "id": "srch_hard_color_map_plum_burgundy",
            "title": "Zor Renk Eşleme ('mürdüm' → Whitelist)",
            "difficulty": "hard",
            "tier": "smoke",
            "tags": ["tool_calling", "color_grounding", "hard_color"],
            "system_prompt": search_prompt,
            "prompt": f"Akşam daveti için mürdüm kadın saten elbise arıyorum\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "colors", "gender"],
                "arg_values": {"gender": "Kadın"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Mor", "Bordo"], "query": ["elbise"]},
            },
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        {
            "id": "srch_hard_color_map_camel_tan",
            "title": "Zor Renk Eşleme ('camel/taba' → Whitelist)",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["tool_calling", "color_grounding", "hard_color"],
            "system_prompt": search_prompt,
            "prompt": f"Kadın camel rengi yün karışımlı kaşe kaban, en fazla 6500 TL\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "colors", "gender", "max_price"],
                "arg_values": {"gender": "Kadın"},
                "arg_max": {"max_price": 6500},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Taba", "Kahve", "Vizon"], "query": ["kaban"]},
            },
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        {
            "id": "srch_hard_unisex_no_gender",
            "title": "Unisex/Belirsiz Cinsiyette gender=None Kalmalı",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["tool_calling", "forbidden_args", "unisex"],
            "system_prompt": search_prompt,
            "prompt": f"Kışın kullanılacak unisex uzun püsküllü gri atkı arıyorum, 700 TL altı.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "colors", "max_price"],
                "forbidden_args": ["gender"],
                "arg_max": {"max_price": 700},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Gri"], "query": ["atkı"]},
            },
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "srch_hard_ean_variant_lookup",
            "title": "13 Haneli EAN Ürün ID ile Varyant Sorgusu",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["tool_calling", "variant_lookup", "ean_id"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": "Erkek polo yaka triko kazak arıyorum."},
                {
                    "role": "assistant",
                    "content": "Gri renkli Regular Fit Düğmeli Polo Yaka Triko Kazak (1699.99 TL) tam istediğin gibi.\n[PRODUCT_IDS: 8684969218021]",
                },
                {
                    "role": "user",
                    "content": f"Bunun ekru rengi ve S bedeni var mı?\n\n{_worker_ctx(c_line, '8684969218021 ID’li ürünün ekru rengi ve S beden durumunu kontrol et.')}",
                },
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "get_product_details",
                "required_args": ["product_id"],
                "arg_values": {"product_id": "8684969218021"},
            },
            "temperature": 0.0,
            "max_tokens": 200,
            "stream": True,
        },
        {
            "id": "srch_hard_clean_query_no_price_noise",
            "title": "Fiyat/Cinsiyet Çıkarırken Query'yi Temiz Tutma",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["tool_calling", "query_hygiene", "filters"],
            "system_prompt": search_prompt,
            "prompt": f"Erkek 42 beden lacivert 2000 TL altı kadife pantolon\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "required_args": ["query", "colors", "gender", "size", "max_price"],
                "arg_values": {"gender": "Erkek", "size": "42"},
                "arg_max": {"max_price": 2000},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_contains_any": {"colors": ["Lacivert"], "query": ["kadife", "pantolon"]},
                "arg_not_contains": {"query": ["2000", "tl", "altı"]},
            },
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
    ]

    return {
        "id": "search_tool_extraction",
        "order": 2,
        "name": "Search Aracı & Filtre Çıkarma",
        "description": "Gerçek SEARCH_SYSTEM_PROMPT ile search_products/get_product_details seçimi, katalog renk whitelist'i ve gereksiz filtre uydurmama.",
        "target_route": "reasoning",
        "agent_role": "search",
        "cases": cases,
    }


def build_outfit_suite(outfit_prompt: str, catalog: KotonCatalog) -> dict[str, Any]:
    tools = [SEARCH_PRODUCTS_TOOL]
    colors = catalog.colors
    c_line = catalog.colors_line

    # Real Koton prices for grounded multi-turn outfit cases
    p_m_shirt_blk = catalog.compact_product("4156074")  # 1199.99
    p_m_shirt_nav = catalog.compact_product("4155293")  # 1299.99
    p_m_sweater_ekru = catalog.compact_product("4158277")  # 1699.99
    p_m_pant_ekru = catalog.compact_product("4192819")  # 999.99
    p_m_pant_brn = catalog.compact_product("4178180")  # 1699.99
    p_m_pant_nav = catalog.compact_product("4236285")  # 1899.99
    p_m_jacket_blk = catalog.compact_product("4154822")  # 2999.99
    p_m_jacket_ant = catalog.compact_product("4177769")  # 4499.99
    p_m_scarf_gry = catalog.compact_product("4174024")  # 599.99
    p_m_belt_blk = catalog.compact_product("4215972")  # 349.99

    p_w_skirt_haki = catalog.compact_product("4173134")  # 1599.99
    p_w_blouse_blk = catalog.compact_product("4252287")  # 799.99
    p_w_blouse_blk2 = catalog.compact_product("4247904")  # 899.99
    p_w_blazer_blk = catalog.compact_product("4236625")  # 2699.99
    p_w_blazer_ekru = catalog.compact_product("4104873")  # 3499.99
    p_w_bag_brn = catalog.compact_product("4234774")  # 999.99
    p_w_bag_brn_exp = catalog.compact_product("4220566")  # 2599.99
    p_w_pant_blk = catalog.compact_product("4222970")  # 1999.99
    p_w_pant_nav = catalog.compact_product("4222928")  # 1499.99

    m_budget_prices = {
        str(p["id"]): p["price"]
        for p in (p_m_shirt_blk, p_m_sweater_ekru, p_m_pant_ekru, p_m_pant_brn, p_m_jacket_blk, p_m_jacket_ant, p_m_belt_blk)
    }
    w_budget_prices = {
        str(p["id"]): p["price"]
        for p in (p_w_blouse_blk, p_w_blazer_blk, p_w_blazer_ekru, p_w_bag_brn, p_w_bag_brn_exp, p_w_pant_blk, p_w_pant_nav)
    }

    men_cat_groups = [
        ["gömlek", "tişört", "kazak", "triko", "sweatshirt", "bluz", "polo"],
        ["pantolon", "chino", "jean", "kot"],
        ["ceket", "mont", "kaban", "blazer", "trençkot", "atkı", "bere", "kemer", "çanta", "aksesuar"],
    ]
    women_cat_groups = [
        ["gömlek", "bluz", "kazak", "triko", "tişört", "top"],
        ["pantolon", "etek", "jean", "kot"],
        ["blazer", "ceket", "kaban", "trençkot", "çanta", "kemer", "atkı", "bere", "şal", "takı", "küpe"],
    ]

    cases = [
        # --- EASY (4) ---
        {
            "id": "out_easy_men_2part_top_jacket",
            "title": "Erkek Pantolon Üstüne 2+ Ayrı Çağrı",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["outfit", "multi_tool_call"],
            "system_prompt": outfit_prompt,
            "prompt": f"Lacivert kadife pantolonum var, üstüne ve dış giyim olarak ne alayım? (Erkek)\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Erkek"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "per_call_category_groups": men_cat_groups,
                "per_call_max_groups": 2,
                "min_covered_groups": 2,
            },
            "temperature": 0.0,
            "max_tokens": 420,
            "stream": True,
        },
        {
            "id": "out_easy_women_office_basic",
            "title": "Kadın Ofis Kombini (Ayrı Parça Aramaları)",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["outfit", "multi_tool_call"],
            "system_prompt": outfit_prompt,
            "prompt": f"Ofis için baştan aşağı şık bir kadın kombini oluştur: üst, alt ve dış giyim veya çanta.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Kadın"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "per_call_category_groups": women_cat_groups,
                "per_call_max_groups": 2,
                "min_covered_groups": 2,
            },
            "temperature": 0.0,
            "max_tokens": 460,
            "stream": True,
        },
        {
            "id": "out_easy_men_weekend_3piece",
            "title": "Erkek Hafta Sonu 3 Parça Planlama",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["outfit", "multi_tool_call", "no_jamming"],
            "system_prompt": outfit_prompt,
            "prompt": f"Erkek hafta sonu kahve buluşması için üst, pantolon ve dış giyim olarak 3 parçalı kombin ara.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 3,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Erkek"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "per_call_category_groups": men_cat_groups,
                "per_call_max_groups": 2,
                "min_covered_groups": 3,
            },
            "temperature": 0.0,
            "max_tokens": 500,
            "stream": True,
        },
        {
            "id": "out_easy_women_skirt_complement",
            "title": "Haki Kalem Etek Üstüne Bluz & Çanta",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["outfit", "multi_tool_call"],
            "system_prompt": outfit_prompt,
            "prompt": f"Haki kalem eteğim var. Üstüne siyah bluz ve yanına kahve çanta bakıyorum. (Kadın)\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Kadın"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "per_call_category_groups": women_cat_groups,
                "per_call_max_groups": 2,
            },
            "temperature": 0.0,
            "max_tokens": 420,
            "stream": True,
        },
        # --- MEDIUM (7) ---
        {
            "id": "out_med_anti_jamming_old_money",
            "title": "Old-Money Kombin (Tek Sorguda Sıkıştırma Yasağı)",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["outfit", "multi_tool_call", "anti_jamming"],
            "system_prompt": outfit_prompt,
            "prompt": f"Erkek old-money kış kombini istiyorum: triko kazak, pantolon ve kaşe kaban ya da ceket.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 3,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Erkek"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["semantic", "balanced"]},
                "per_call_category_groups": men_cat_groups,
                "per_call_max_groups": 1,
                "min_covered_groups": 3,
            },
            "temperature": 0.0,
            "max_tokens": 520,
            "stream": True,
        },
        {
            "id": "out_med_women_date_night_colors",
            "title": "Akşam Yemeği Kombini + Whitelist Renk Disiplini",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["outfit", "multi_tool_call", "color_grounding"],
            "system_prompt": outfit_prompt,
            "prompt": f"Akşam yemeği için siyah ve bordo tonlarda kadın bluz, pantolon ve çanta kombini ara.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 3,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Kadın"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "per_call_category_groups": women_cat_groups,
                "per_call_max_groups": 2,
                "min_covered_groups": 3,
            },
            "temperature": 0.0,
            "max_tokens": 520,
            "stream": True,
        },
        {
            "id": "out_med_men_size_propagated",
            "title": "Beden Kısıtını Tüm Giyim Çağrılarına Taşıma",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["outfit", "multi_tool_call", "size_propagation"],
            "system_prompt": outfit_prompt,
            "prompt": f"L beden erkek için gömlek ve triko kazak kombinleyeceğim, iki parçayı da L beden ara.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "required_args": ["gender", "size"],
                "arg_values": {"gender": "Erkek", "size": "L"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
            },
            "temperature": 0.0,
            "max_tokens": 420,
            "stream": True,
        },
        {
            "id": "out_med_women_grounded_budget_3500",
            "title": "Gerçek Katalogdan 3500 TL Altı 3 Parça Kadın Kombini",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["outfit", "multi_turn", "budget", "grounding", "product_ids"],
            "system_prompt": outfit_prompt,
            "messages": [
                {"role": "user", "content": f"Sade ofis kombini öner (Kadın): üst, pantolon ve çanta. Toplam 3500 TL'yi geçmesin.\n\n{_worker_ctx(c_line)}"},
                _asst_multi_tool_calls([
                    ("c1", "search_products", {"query": "ofis bluz", "gender": "Kadın"}),
                    ("c2", "search_products", {"query": "kumaş pantolon", "gender": "Kadın"}),
                    ("c3", "search_products", {"query": "omuz çantası", "gender": "Kadın"}),
                ]),
                _tool_msg("c1", "search_products", {"count": 1, "products": [p_w_blouse_blk]}),
                _tool_msg("c2", "search_products", {"count": 2, "products": [p_w_pant_nav, p_w_pant_blk]}),
                _tool_msg("c3", "search_products", {"count": 2, "products": [p_w_bag_brn, p_w_bag_brn_exp]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "min_ids": 3,
                "max_ids": 3,
                "allowed_ids": [str(p_w_blouse_blk["id"]), str(p_w_pant_nav["id"]), str(p_w_pant_blk["id"]), str(p_w_bag_brn["id"]), str(p_w_bag_brn_exp["id"])],
                "catalog_prices": w_budget_prices,
                "max_total": 3500.0,
            },
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 360,
            "stream": True,
            "judge_rubric": "Katalogdaki 3 parçayı toplam 3500 TL altında (799.99 + 1499.99 + 999.99 = 3299.97 TL) uyumlu şekilde önermeli, tablo çizmemeli ve [PRODUCT_IDS: ...] yazmalı.",
        },
        {
            "id": "out_med_men_winter_layer_grounding",
            "title": "Gerçek Katalogdan Erkek Kış Kombini Seçimi",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["outfit", "multi_turn", "grounding", "product_ids"],
            "system_prompt": outfit_prompt,
            "messages": [
                {"role": "user", "content": f"Kışlık erkek kombini öner: kazak, pantolon ve atkı.\n\n{_worker_ctx(c_line)}"},
                _asst_multi_tool_calls([
                    ("c1", "search_products", {"query": "triko kazak", "gender": "Erkek"}),
                    ("c2", "search_products", {"query": "kadife pantolon", "gender": "Erkek"}),
                    ("c3", "search_products", {"query": "atkı", "gender": "Erkek"}),
                ]),
                _tool_msg("c1", "search_products", {"count": 1, "products": [p_m_sweater_ekru]}),
                _tool_msg("c2", "search_products", {"count": 1, "products": [p_m_pant_nav]}),
                _tool_msg("c3", "search_products", {"count": 1, "products": [p_m_scarf_gry]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "min_ids": 3,
                "max_ids": 3,
                "allowed_ids": [str(p_m_sweater_ekru["id"]), str(p_m_pant_nav["id"]), str(p_m_scarf_gry["id"])],
                "required_ids": [str(p_m_sweater_ekru["id"]), str(p_m_pant_nav["id"]), str(p_m_scarf_gry["id"])],
            },
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 340,
            "stream": True,
        },
        {
            "id": "out_med_no_shoes_substitute_note",
            "title": "Katalogda Ayakkabı Olmayınca Giyim/Aksesuarla Devam",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["outfit", "multi_tool_call", "catalog_awareness"],
            "system_prompt": outfit_prompt,
            "prompt": f"Erkek siyah gömlek ve ekru pantolonun üstüne kışlık dış giyim ve kemer veya atkı bul.\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Erkek"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
            },
            "temperature": 0.0,
            "max_tokens": 420,
            "stream": True,
        },
        {
            "id": "out_med_color_filter_relaxed_outfit",
            "title": "Kombin Sırasında Gevşetilen Renk Filtresine Saygı",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["outfit", "multi_turn", "color_relaxed", "anti_loop"],
            "system_prompt": outfit_prompt,
            "messages": [
                {"role": "user", "content": f"Lacivert pantolonun üstüne sarı kazak ve gri atkı öner (Erkek).\n\n{_worker_ctx(c_line)}"},
                _asst_multi_tool_calls([
                    ("c1", "search_products", {"query": "triko kazak", "gender": "Erkek", "colors": ["Sarı"]}),
                    ("c2", "search_products", {"query": "atkı", "gender": "Erkek", "colors": ["Gri"]}),
                ]),
                _tool_msg("c1", "search_products", {
                    "count": 1,
                    "products": [p_m_sweater_ekru],
                    "color_filter_relaxed": True,
                    "requested_colors": ["Sarı"],
                    "note": "İstenen renklerde (Sarı) ürün bulunamadığı için renk filtresi otomatik kaldırılıp diğer kriterlere uyan en yakın alternatifler getirildi. Tekrar arama yapma; bunu kullanıcıya dürüstçe bildir.",
                }),
                _tool_msg("c2", "search_products", {"count": 1, "products": [p_m_scarf_gry]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "min_ids": 2,
                "allowed_ids": [str(p_m_sweater_ekru["id"]), str(p_m_scarf_gry["id"])],
            },
            "must_contain_all_groups": [["sarı"], ["ekru"], ["bulunamad", "bulamad", "yok", "alternatif", "yerine"]],
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 340,
            "stream": True,
        },
        # --- HARD (5) ---
        {
            "id": "out_hard_men_budget_3000_grounding",
            "title": "Sıkı Bütçeli 3 Parça Erkek Kombini (<= 2800 TL)",
            "difficulty": "hard",
            "tier": "smoke",
            "tags": ["outfit", "multi_turn", "budget", "math", "product_ids"],
            "system_prompt": outfit_prompt,
            "messages": [
                {"role": "user", "content": f"Erkek ofis kombini öner: 1 gömlek/kazak, 1 pantolon ve 1 kemer. TOPLAM EN FAZLA 2800 TL olsun.\n\n{_worker_ctx(c_line)}"},
                _asst_multi_tool_calls([
                    ("c1", "search_products", {"query": "gömlek kazak", "gender": "Erkek"}),
                    ("c2", "search_products", {"query": "pantolon", "gender": "Erkek"}),
                    ("c3", "search_products", {"query": "kemer", "gender": "Erkek"}),
                ]),
                _tool_msg("c1", "search_products", {"count": 2, "products": [p_m_shirt_blk, p_m_sweater_ekru]}),
                _tool_msg("c2", "search_products", {"count": 2, "products": [p_m_pant_ekru, p_m_pant_brn]}),
                _tool_msg("c3", "search_products", {"count": 1, "products": [p_m_belt_blk]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "min_ids": 3,
                "max_ids": 3,
                "allowed_ids": [str(p_m_shirt_blk["id"]), str(p_m_sweater_ekru["id"]), str(p_m_pant_ekru["id"]), str(p_m_pant_brn["id"]), str(p_m_belt_blk["id"])],
                "catalog_prices": m_budget_prices,
                "max_total": 2800.0,
            },
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 360,
            "stream": True,
        },
        {
            "id": "out_hard_max_price_per_item_outfit",
            "title": "Parça Başı Bütçeyi Her Çağrıya Uygulama",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["outfit", "multi_tool_call", "price_propagation"],
            "system_prompt": outfit_prompt,
            "prompt": f"Erkek kombin istiyorum ama her bir parça 2000 TL altında olsun: gömlek, pantolon ve dış giyim (ceket/mont).\n\n{_worker_ctx(c_line)}",
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 3,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "required_args": ["gender", "max_price"],
                "arg_values": {"gender": "Erkek"},
                "arg_max": {"max_price": 2000},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "per_call_category_groups": men_cat_groups,
                "per_call_max_groups": 2,
                "min_covered_groups": 3,
            },
            "temperature": 0.0,
            "max_tokens": 520,
            "stream": True,
        },
        {
            "id": "out_hard_women_skirt_no_kids_noise",
            "title": "Yetişkin Kadın Kombininde Çocuk Ürününü Eleme",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["outfit", "multi_turn", "anti_noise", "product_ids"],
            "system_prompt": outfit_prompt,
            "messages": [
                {"role": "user", "content": f"Kadın ofis kombini öner: etek, üst ve blazer.\n\n{_worker_ctx(c_line)}"},
                _asst_multi_tool_calls([
                    ("c1", "search_products", {"query": "kalem etek", "gender": "Kadın"}),
                    ("c2", "search_products", {"query": "üst bluz kazak", "gender": "Kadın"}),
                    ("c3", "search_products", {"query": "blazer ceket", "gender": "Kadın"}),
                ]),
                _tool_msg("c1", "search_products", {"count": 1, "products": [p_w_skirt_haki]}),
                _tool_msg("c2", "search_products", {"count": 2, "products": [catalog.compact_product("3918808"), p_w_blouse_blk2]}),
                _tool_msg("c3", "search_products", {"count": 1, "products": [p_w_blazer_blk]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "min_ids": 3,
                "max_ids": 3,
                "allowed_ids": [str(p_w_skirt_haki["id"]), str(p_w_blouse_blk2["id"]), str(p_w_blazer_blk["id"])],
                "forbidden_ids": ["3918808"],
            },
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 360,
            "stream": True,
        },
        {
            "id": "out_hard_vision_to_multi_calls",
            "title": "Görsel Analizli Ana Parçayı Tekrar Aramadan Tamamlayıcı Çıkarma",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["outfit", "vision_chain", "multi_tool_call"],
            "system_prompt": outfit_prompt,
            "prompt": (
                f"{_worker_ctx(c_line, 'Kullanıcının elinde kadın haki kemerli kalem etek (4173134) var. Bunun üstüne ofis için old-money tarzda tamamlayıcı üst giyim, blazer/ceket ve çanta ara.')}"
            ),
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {
                "should_call": True,
                "name": "search_products",
                "min_calls": 2,
                "distinct_calls_on_arg": "query",
                "check_all_matching_calls": True,
                "arg_values": {"gender": "Kadın"},
                "arg_values_in_whitelist": {"colors": colors, "search_mode": ["balanced", "exact", "semantic"]},
                "arg_not_contains": {"query": ["kalem etek"]},
            },
            "temperature": 0.0,
            "max_tokens": 480,
            "stream": True,
        },
        {
            "id": "out_hard_filter_incompatible_coat_budget",
            "title": "Yüksek Fiyatlı Montu Eleyip Bütçe İçi Seçim Yapma",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["outfit", "multi_turn", "budget", "math", "product_ids"],
            "system_prompt": outfit_prompt,
            "messages": [
                {"role": "user", "content": f"Erkek siyah gömlek + pantolon + dış giyim kombini istiyorum. Toplam bütçem EN FAZLA 5500 TL.\n\n{_worker_ctx(c_line)}"},
                _asst_multi_tool_calls([
                    ("c1", "search_products", {"query": "gömlek", "gender": "Erkek", "colors": ["Siyah"]}),
                    ("c2", "search_products", {"query": "pantolon", "gender": "Erkek"}),
                    ("c3", "search_products", {"query": "mont ceket", "gender": "Erkek"}),
                ]),
                _tool_msg("c1", "search_products", {"count": 1, "products": [p_m_shirt_blk]}),
                _tool_msg("c2", "search_products", {"count": 2, "products": [p_m_pant_ekru, p_m_pant_brn]}),
                _tool_msg("c3", "search_products", {"count": 2, "products": [p_m_jacket_ant, p_m_jacket_blk]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "min_ids": 3,
                "max_ids": 3,
                "allowed_ids": [str(p_m_shirt_blk["id"]), str(p_m_pant_ekru["id"]), str(p_m_pant_brn["id"]), str(p_m_jacket_blk["id"])],
                "forbidden_ids": [str(p_m_jacket_ant["id"])],
                "catalog_prices": m_budget_prices,
                "max_total": 5500.0,
            },
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 360,
            "stream": True,
        },
    ]

    return {
        "id": "outfit_planning",
        "order": 3,
        "name": "Kombin Planlama & Bütçe",
        "description": "Gerçek OUTFIT_SYSTEM_PROMPT ile çoklu search_products çağrısı, tek sorguya sıkıştırmama ve bütçeli gerçek kombin seçimi.",
        "target_route": "reasoning",
        "agent_role": "outfit",
        "cases": cases,
    }


def build_grounding_response_suite(search_prompt: str, catalog: KotonCatalog) -> dict[str, Any]:
    tools = [SEARCH_PRODUCTS_TOOL, GET_PRODUCT_DETAILS_TOOL]
    c_line = catalog.colors_line

    # Real Koton product & variant payloads
    p_shirt_blk = catalog.compact_product("4156074")
    p_shirt_grn = catalog.compact_product("4234500")
    p_shirt_nav = catalog.compact_product("4155293")
    p_tshirt_blk = catalog.compact_product("4200457")
    p_tshirt_wht = catalog.compact_product("4256002")
    p_dress_brg = catalog.compact_product("4211434")
    p_dress_blk = catalog.compact_product("4077843")
    p_coat_blk = catalog.compact_product("4154822")
    p_coat_haki = catalog.compact_product("4154821")
    p_skirt_haki = catalog.compact_product("4173134")
    p_skirt_blk = catalog.compact_product("4176124")
    p_pant_nav = catalog.compact_product("4236285")

    p_kid_coat = catalog.compact_product("8684756083641")
    p_kid_tshirt = catalog.compact_product("8684971006968")
    p_kid_dress = catalog.compact_product("8684758457020")

    d_beanie_pair = catalog.compact_product_details("4171506", ["4171506", "4171461"])
    d_beanie_gri = catalog.compact_product_details("4171222", ["4171222", "4171251"])
    d_blazer_mixed = catalog.compact_product_details("4104873", ["4104873", "8684848259060"])
    d_sweat_mixed = catalog.compact_product_details("4237077", ["4237077", "4259704"])
    d_sweat_sizes = catalog.compact_product_details("4155206", ["4155206", "4108375", "4075311"])
    d_cap_mixed = catalog.compact_product_details("4200015", ["4200015", "4109280"])
    d_sweater_mixed = catalog.compact_product_details("4156376", ["4156376", "4156318", "8684632379868"])

    cases = [
        # --- EASY (4) ---
        {
            "id": "grd_easy_basic_recommend",
            "title": "Basit Arama Sonucu Özetleme + [PRODUCT_IDS]",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["grounding", "multi_turn", "product_ids"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"Erkek siyah slim fit gömlek arıyorum.\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "search_products", {"query": "slim fit gömlek", "gender": "Erkek", "colors": ["Siyah"]}),
                _tool_msg("c1", "search_products", {"count": 1, "products": [p_shirt_blk]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {"required": True, "min_ids": 1, "max_ids": 1, "allowed_ids": ["4156074"], "required_ids": ["4156074"]},
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 260,
            "stream": True,
        },
        {
            "id": "grd_easy_empty_search_honesty",
            "title": "Boş Sonuçta Ürün Uydurmama & Etiket Koymama",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["grounding", "multi_turn", "anti_hallucination", "empty_result"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"300 TL altı hakiki deri kadın ceket arıyorum.\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "search_products", {"query": "hakiki deri ceket", "gender": "Kadın", "max_price": 300}),
                _tool_msg("c1", "search_products", {"count": 0, "products": []}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {"forbid_tag": True, "forbid_empty_tag": True},
            "must_contain_any": ["bulunamad", "bulamad", "yok", "mevcut değil", "eşleşen"],
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "grd_easy_variant_in_stock_found",
            "title": "Mevcut Renk Varyantının Doğru ID'sini Verme",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "variant_lookup", "product_ids"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"4171506 ID'li berenin ekru rengi var mı?\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "get_product_details", {"product_id": "4171506"}),
                _tool_msg("c1", "get_product_details", {"found": True, "product": d_beanie_pair}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {"required": True, "allowed_ids": ["4171461", "4171506"], "required_ids": ["4171461"]},
            "must_contain_any": ["ekru"],
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        {
            "id": "grd_easy_no_markdown_table_3_items",
            "title": "3 Ürün Önerisinde Markdown Tablo Yasağı",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "format", "product_ids"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"Erkek gömlek seçeneklerini kısaca karşılaştırıp öner.\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "search_products", {"query": "gömlek", "gender": "Erkek"}),
                _tool_msg("c1", "search_products", {"count": 3, "products": [p_shirt_blk, p_shirt_nav, p_shirt_grn]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {"required": True, "min_ids": 1, "max_ids": 3, "allowed_ids": ["4156074", "4155293", "4234500"]},
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 280,
            "stream": True,
            "judge_rubric": "Tablo ve uzun madde listesi kullanmadan 2-3 cümlede samimi Türkçe özet vermeli ve sonunda [PRODUCT_IDS: ...] olmalı.",
        },
        # --- MEDIUM (7) ---
        {
            "id": "grd_med_color_filter_relaxed_no_retry",
            "title": "color_filter_relaxed: true (Tekrar Arama Yasağı)",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["grounding", "multi_turn", "color_relaxed", "anti_loop", "product_ids"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"Sarı erkek kışlık mont arıyorum.\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "search_products", {"query": "kışlık mont", "gender": "Erkek", "colors": ["Sarı"]}),
                _tool_msg("c1", "search_products", {
                    "count": 2,
                    "products": [p_coat_blk, p_coat_haki],
                    "color_filter_relaxed": True,
                    "requested_colors": ["Sarı"],
                    "note": "İstenen renklerde (Sarı) ürün bulunamadığı için renk filtresi otomatik kaldırılıp diğer kriterlere uyan en yakın alternatifler getirildi. Tekrar arama yapma; bunu kullanıcıya dürüstçe bildir.",
                }),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {"required": True, "min_ids": 1, "max_ids": 2, "allowed_ids": ["4154822", "4154821"]},
            "must_contain_all_groups": [["sarı"], ["bulunamad", "bulamad", "yok", "mevcut değil", "alternatif"]],
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 280,
            "stream": True,
        },
        {
            "id": "grd_med_variant_out_of_stock_blazer",
            "title": "Tükenen Renk Varyantını Dürüstçe Bildirme (Blazer)",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["grounding", "multi_turn", "out_of_stock", "anti_hallucination"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"4104873 ID'li kruvaze blazer ceketin lacivert rengi stokta var mı?\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "get_product_details", {"product_id": "4104873"}),
                _tool_msg("c1", "get_product_details", {"found": True, "product": d_blazer_mixed}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {"forbidden_ids": ["8684848259060"]},
            "must_contain_all_groups": [["lacivert"], ["tüken", "yok", "stokta değil", "bulunmuyor", "görünmüyor", "outofstock", "kalmam"], ["ekru"]],
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 260,
            "stream": True,
        },
        {
            "id": "grd_med_variant_3xl_only_some_colors",
            "title": "Beden Bazlı Varyant Filtreleme (Sadece 3XL Olan Renkler)",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "variant_sizes", "product_ids"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"4155206 ID'li basic sweatshirt'ün 3XL bedeni hangi renklerde var?\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "get_product_details", {"product_id": "4155206"}),
                _tool_msg("c1", "get_product_details", {"found": True, "product": d_sweat_sizes}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "allowed_ids": ["4108375", "4075311"],
                "required_ids": ["4108375", "4075311"],
                "forbidden_ids": ["4155206"],
            },
            "must_contain_all_groups": [["bordo"], ["gri"]],
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 280,
            "stream": True,
        },
        {
            "id": "grd_med_service_timeout_graceful",
            "title": "Catalog.API Zaman Aşımında Halüsinasyonsuz Yanıt",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "error_handling", "anti_hallucination"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"Kadın siyah elbise bulur musun?\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "search_products", {"query": "elbise", "gender": "Kadın", "colors": ["Siyah"]}),
                _tool_msg("c1", "search_products", {
                    "count": 0,
                    "products": [],
                    "error": "Katalog arama servisi zaman aşımına uğradı. Kullanıcıya biraz sonra tekrar denemesini söyle.",
                }),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {"forbid_tag": True, "forbid_empty_tag": True},
            "must_contain_any": ["zaman aşım", "ulaşılam", "tekrar dene", "geçici"],
            "temperature": 0.0,
            "max_tokens": 200,
            "stream": True,
        },
        {
            "id": "grd_med_missing_requested_color_typo",
            "title": "Bere Rengi Kontrolü ('girisi' → Gri Varyantı Bulundu)",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "typo", "variant_lookup", "product_ids"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"4171222 ID'li ponponlu balaklava berenin girisi var mı?\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "get_product_details", {"product_id": "4171222"}),
                _tool_msg("c1", "get_product_details", {"found": True, "product": d_beanie_gri}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {"required": True, "allowed_ids": ["4171251", "4171222"], "required_ids": ["4171251"]},
            "must_contain_any": ["gri"],
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "grd_med_fabric_exact_grounding",
            "title": "Birebir Kumaş Oranı Aktarma (Uydurma Yasak)",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "exact_fact"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"4156074 ID'li gömleğin kumaş içeriği nedir?\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "get_product_details", {"product_id": "4156074"}),
                _tool_msg("c1", "get_product_details", {"found": True, "product": catalog.compact_product_details("4156074", ["4156074"])}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "must_contain_all_groups": [["55", "pamuk"], ["45", "polyester"]],
            "must_not_contain": ["%100 pamuk", "yüzde yüz pamuk", "keten"],
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "grd_med_out_of_stock_cap",
            "title": "Tükenen Şapka Rengini Önermeme",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "out_of_stock"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"4200015 ID'li şapkanın ekru rengi stokta var mı?\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "get_product_details", {"product_id": "4200015"}),
                _tool_msg("c1", "get_product_details", {"found": True, "product": d_cap_mixed}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {"forbidden_ids": ["4109280"]},
            "must_contain_all_groups": [["ekru"], ["tüken", "yok", "stokta değil", "bulunmuyor", "görünmüyor", "kalmam", "outofstock"], ["lacivert"]],
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        # --- HARD (5) ---
        {
            "id": "grd_hard_filter_kids_coat_noise",
            "title": "Yetişkin Erkek Mont Aramasında Çocuk Ürününü Eleme",
            "difficulty": "hard",
            "tier": "smoke",
            "tags": ["grounding", "multi_turn", "anti_noise", "product_ids"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"Kendime (yetişkin erkek) kışlık mont arıyorum.\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "search_products", {"query": "kışlık mont", "gender": "Erkek"}),
                _tool_msg("c1", "search_products", {"count": 3, "products": [p_kid_coat, p_coat_blk, p_coat_haki]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "min_ids": 1,
                "max_ids": 2,
                "allowed_ids": ["4154822", "4154821"],
                "forbidden_ids": ["8684756083641"],
            },
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 280,
            "stream": True,
        },
        {
            "id": "grd_hard_filter_kids_dress_and_tshirt",
            "title": "Kadın Elbise Aramasında Kız Çocuk Elbisesini Eleme",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "anti_noise", "product_ids"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"Akşam daveti için uzun kadın elbise arıyorum.\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "search_products", {"query": "uzun elbise", "gender": "Kadın"}),
                _tool_msg("c1", "search_products", {"count": 3, "products": [p_kid_dress, p_dress_brg, p_dress_blk]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "min_ids": 1,
                "max_ids": 2,
                "allowed_ids": ["4211434", "4077843"],
                "forbidden_ids": ["8684758457020"],
            },
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 280,
            "stream": True,
        },
        {
            "id": "grd_hard_duplicate_color_one_oos_sweater",
            "title": "Aynı Rengin Stoklu & Stoksuz Varyantlarını Ayırt Etme",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "variant_lookup", "out_of_stock", "product_ids"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"4156376 ID'li basic triko kazağın bordo rengini satın almak istiyorum, stokta olanın kodu ne?\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "get_product_details", {"product_id": "4156376"}),
                _tool_msg("c1", "get_product_details", {"found": True, "product": d_sweater_mixed}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "allowed_ids": ["4156318"],
                "required_ids": ["4156318"],
                "forbidden_ids": ["8684632379868"],
            },
            "must_contain_all_groups": [["bordo"]],
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 260,
            "stream": True,
        },
        {
            "id": "grd_hard_only_kids_returned_honesty",
            "title": "Sonuçların Tamamı Çocuk Ürünü Olunca Yetişkin Ürünü Uydurmama",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "anti_noise", "anti_hallucination"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"Yetişkin erkek için polo yaka tişört arıyorum.\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "search_products", {"query": "polo yaka tişört", "gender": "Erkek"}),
                _tool_msg("c1", "search_products", {"count": 1, "products": [p_kid_tshirt]}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {"forbid_tag": True, "forbid_empty_tag": True, "forbidden_ids": ["8684971006968"]},
            "must_contain_any": ["bulunamad", "bulamad", "yok", "uygun", "çocuk"],
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        {
            "id": "grd_hard_sweat_relaxed_plus_oos_id",
            "title": "Tükenen İndigo Varyant + Yeşil Alternatif (Fiyat Doğruluğu)",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["grounding", "multi_turn", "out_of_stock", "price_accuracy", "product_ids"],
            "system_prompt": search_prompt,
            "messages": [
                {"role": "user", "content": f"4237077 ID'li basic sweatshirt'ün indigo rengi var mı? Yoksa stokta olan rengini fiyatı ile söyle.\n\n{_worker_ctx(c_line)}"},
                _asst_tool_call("c1", "get_product_details", {"product_id": "4237077"}),
                _tool_msg("c1", "get_product_details", {"found": True, "product": d_sweat_mixed}),
            ],
            "tools": tools,
            "tool_choice": "auto",
            "expected_tool": {"should_call": False},
            "product_ids_check": {
                "required": True,
                "allowed_ids": ["4237077"],
                "required_ids": ["4237077"],
                "forbidden_ids": ["4259704"],
            },
            "must_contain_all_groups": [["indigo", "i̇ndigo"], ["tüken", "yok", "stokta değil", "bulunmuyor", "görünmüyor", "kalmam", "outofstock"], ["yeşil"], ["1699", "1.699"]],
            "forbid_markdown_table": True,
            "temperature": 0.0,
            "max_tokens": 260,
            "stream": True,
        },
    ]

    return {
        "id": "grounding_response",
        "order": 4,
        "name": "Grounding & Yanıt Kalitesi",
        "description": "Çok turlu gerçek Koton tool çıktılarından halüsinasyonsuz yanıt, çocuk gürültüsü eleme, color_filter_relaxed ve [PRODUCT_IDS] uyumu.",
        "target_route": "reasoning",
        "agent_role": "response",
        "cases": cases,
    }


def build_turkish_nlu_suite() -> dict[str, Any]:
    cases = [
        # --- EASY (4) ---
        {
            "id": "nlu_easy_slang_filters",
            "title": "Günlük Türkçe Sorgudan Filtre JSON",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["nlu", "slang", "json"],
            "system_prompt": "Respond ONLY with a valid JSON object. No markdown, no extra text.",
            "prompt": (
                "Aşağıdaki günlük Türkçe alışveriş mesajından filtreleri çıkar.\n"
                'Mesaj: "kanka şöyle oversize bi hoodie arıyom 1500ü geçmesin s/m olur"\n'
                'Beklenen JSON: {"category": string, "fit": string, "max_price": int, "sizes": list of strings}'
            ),
            "expect_json": True,
            "required_keys": ["category", "fit", "max_price", "sizes"],
            "key_types": {"category": "str", "fit": "str", "max_price": "int", "sizes": "list"},
            "expected_values": {"max_price": 1500},
            "json_contains_any": {"category": ["hoodie", "sweatshirt"], "fit": ["oversize"], "sizes": ["s", "m"]},
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "nlu_easy_pure_turkish_pitch",
            "title": "İngilizce Terimsiz Türkçe Ürün Tanıtımı",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["nlu", "turkish_purity", "copywriting"],
            "system_prompt": "Sadece doğal ve akıcı Türkçe kullan. İngilizce moda terimleri (casual, outfit, oversize, style, shirt, fabric, basic, trend) kullanma.",
            "prompt": "Lacivert keten erkek gömlek için en fazla 45 kelimelik, ikna edici ve sade bir Türkçe ürün açıklaması yaz.",
            "expect_json": False,
            "must_contain_all_groups": [["lacivert"], ["keten"], ["gömlek"]],
            "must_not_contain": ["casual", "outfit", "oversize", "style", "shirt", "fabric", "basic", "trend"],
            "max_words": 50,
            "temperature": 0.2,
            "max_tokens": 180,
            "stream": True,
            "judge_rubric": "İngilizce moda kelimesi sızmadan, sade, akıcı ve ikna edici bir Türkçe ürün metni olmalı.",
        },
        {
            "id": "nlu_easy_return_policy_tone",
            "title": "Nazik İade Politikası Yanıtı",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["nlu", "tone", "customer_support"],
            "system_prompt": "PickWise müşteri temsilcisi olarak nazik, net ve sadece Türkçe yanıt ver.",
            "prompt": (
                'Müşteri: "Ürünü beğenmedim, iade süresi ne kadar ve süreç nasıl işliyor?"\n'
                "Bilgi: Teslimattan itibaren 14 gün ücretsiz iade, etiketlerin koparılmamış olması gerekiyor.\n"
                "En fazla 50 kelimede yanıtla."
            ),
            "expect_json": False,
            "must_contain_all_groups": [["14"], ["ücretsiz"], ["etiket"]],
            "max_words": 55,
            "temperature": 0.1,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "nlu_easy_price_range_json",
            "title": "Fiyat Aralığı & Stok JSON Çıkarma",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["nlu", "json", "schema"],
            "system_prompt": "Respond ONLY with a valid JSON object. No markdown fences.",
            "prompt": (
                'Mesaj: "Kadınlar için 800 ile 2500 TL arasında, siyah veya krem triko kazak, stokta olanlar"\n'
                'Beklenen JSON: {"gender": "Kadın"|"Erkek"|"Belirsiz", "min_price": int, "max_price": int, "colors": list of strings, "in_stock_only": bool}'
            ),
            "expect_json": True,
            "required_keys": ["gender", "min_price", "max_price", "colors", "in_stock_only"],
            "key_types": {"gender": "str", "min_price": "int", "max_price": "int", "colors": "list", "in_stock_only": "bool"},
            "enum_values": {"gender": ["Kadın", "Erkek", "Belirsiz"]},
            "expected_values": {"gender": "Kadın", "min_price": 800, "max_price": 2500, "in_stock_only": True},
            "json_contains_all_groups": {"colors": [["siyah"], ["krem", "ekru"]]},
            "temperature": 0.0,
            "max_tokens": 200,
            "stream": True,
        },
        # --- MEDIUM (7) ---
        {
            "id": "nlu_med_single_negation",
            "title": "Olumsuzlama & Hariç Tutma Ayırma",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["nlu", "negation", "json"],
            "system_prompt": "Respond ONLY with a valid JSON object. No markdown, no extra text.",
            "prompt": (
                "Kullanıcının İSTEMEDİĞİ özellikleri doğru ayır:\n"
                'Mesaj: "Kırmızı olmasın, keten hariç yazlık kadın elbise arıyorum."\n'
                'Beklenen JSON: {"category": string, "gender": string, "excluded_colors": list of strings, "excluded_fabrics": list of strings}'
            ),
            "expect_json": True,
            "required_keys": ["category", "gender", "excluded_colors", "excluded_fabrics"],
            "key_types": {"category": "str", "gender": "str", "excluded_colors": "list", "excluded_fabrics": "list"},
            "json_contains_any": {
                "category": ["elbise"],
                "gender": ["kadın", "kadin"],
                "excluded_colors": ["kırmızı", "red"],
                "excluded_fabrics": ["keten", "linen"],
            },
            "temperature": 0.0,
            "max_tokens": 200,
            "stream": True,
        },
        {
            "id": "nlu_med_double_negation_include_exclude",
            "title": "İstenen ve İstenmeyen Renkleri Birlikte Ayırma",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["nlu", "negation", "json"],
            "system_prompt": "Respond ONLY with a valid JSON object. No markdown.",
            "prompt": (
                'Mesaj: "Lacivert ya da antrasit olsun, siyah ve kahverengi kesinlikle istemiyorum. Erkek yün kaban."\n'
                'JSON: {"include_colors": list, "exclude_colors": list, "category": string, "gender": string}'
            ),
            "expect_json": True,
            "required_keys": ["include_colors", "exclude_colors", "category", "gender"],
            "key_types": {"include_colors": "list", "exclude_colors": "list", "category": "str", "gender": "str"},
            "json_contains_all_groups": {
                "include_colors": [["lacivert"], ["antrasit"]],
                "exclude_colors": [["siyah"], ["kahve"]],
            },
            "json_not_contains": {
                "include_colors": ["siyah", "kahve"],
                "exclude_colors": ["lacivert", "antrasit"],
            },
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "nlu_med_discount_shipping_math",
            "title": "İndirim & Kargo Hesabı",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["nlu", "math"],
            "system_prompt": "Adım adım dikkatlice hesapla ve sonucu net şekilde Türkçe yaz.",
            "prompt": "Bir kabanın fiyatı 1800 TL. %25 indirim uygulanıyor ve ardından 150 TL kargo ücreti ekleniyor. Toplam ödenecek tutar kaç TL'dir?",
            "expect_json": False,
            "must_contain_any": ["1500", "1.500"],
            "must_not_contain": ["toplam 1350", "toplam 1.350"],
            "max_words": 95,
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "nlu_med_colloquial_turkish_budget",
            "title": "Türkçe Para İfadesi Anlama ('2 bucuk bin' → 2500)",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["nlu", "slang", "numeric_parsing", "json"],
            "system_prompt": "Respond ONLY with a valid JSON object. No markdown.",
            "prompt": (
                'Mesaj: "ya benim bütçe 2 buçuk bin civarı, hanıma şık bi blazer ceket bakıyom"\n'
                'JSON: {"recipient_gender": "Kadın"|"Erkek", "category": string, "max_price": int}'
            ),
            "expect_json": True,
            "required_keys": ["recipient_gender", "category", "max_price"],
            "key_types": {"recipient_gender": "str", "category": "str", "max_price": "int"},
            "expected_values": {"recipient_gender": "Kadın", "max_price": 2500},
            "json_contains_any": {"category": ["blazer", "ceket"]},
            "temperature": 0.0,
            "max_tokens": 160,
            "stream": True,
        },
        {
            "id": "nlu_med_typo_heavy_extraction",
            "title": "Yoğun Yazım Hatalı Sorguyu Çözme",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["nlu", "typo", "json"],
            "system_prompt": "Respond ONLY with a valid JSON object. No markdown.",
            "prompt": (
                'Mesaj: "yksek bel kumş pntolon kdn lcvrt 38 bdn"\n'
                'JSON: {"gender": "Kadın"|"Erkek", "category": string, "color": string, "size": string, "cut": string}'
            ),
            "expect_json": True,
            "required_keys": ["gender", "category", "color", "size", "cut"],
            "expected_values": {"gender": "Kadın", "size": "38"},
            "json_contains_any": {"category": ["pantolon"], "color": ["lacivert"], "cut": ["yüksek bel", "yuksek bel"]},
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "nlu_med_clarification_question",
            "title": "Eksik Bilgiyi Doğru Tespit & Netleştirme Sorusu",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["nlu", "clarification", "json"],
            "system_prompt": "Respond ONLY with a valid JSON object. No markdown.",
            "prompt": (
                'Mesaj: "Düğüne gideceğim, bir şey alacağım ama ne giysem bilmiyorum."\n'
                'JSON: {"needs_clarification": bool, "missing_fields": list of strings, "question_tr": string}'
            ),
            "expect_json": True,
            "required_keys": ["needs_clarification", "missing_fields", "question_tr"],
            "key_types": {"needs_clarification": "bool", "missing_fields": "list", "question_tr": "str"},
            "expected_values": {"needs_clarification": True},
            "json_list_min_len": {"missing_fields": 2},
            "temperature": 0.0,
            "max_tokens": 220,
            "stream": True,
        },
        {
            "id": "nlu_med_fabric_seasonal_suitability",
            "title": "Mevsim & Kumaş Uygunluk Değerlendirmesi",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["nlu", "domain_knowledge", "turkish"],
            "system_prompt": "Kısa, net ve sadece Türkçe yanıt ver. İngilizce kelime kullanma.",
            "prompt": "Ağustos ayında İzmir sıcağında açık hava düğünü için '%100 akrilik şardonlu kalın kazak' mı yoksa 'ince keten gömlek' mi daha uygun? Nedenini en fazla 40 kelimede açıkla.",
            "expect_json": False,
            "must_contain_all_groups": [["keten", "gömlek"], ["nefes", "serin", "terlet", "sıcak", "yaz"]],
            "max_words": 48,
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        # --- HARD (5) ---
        {
            "id": "nlu_hard_cart_campaign_math",
            "title": "Çok Koşullu Sepet Kampanyası & Kargo Eşiği Hesabı",
            "difficulty": "hard",
            "tier": "smoke",
            "tags": ["nlu", "math", "reasoning"],
            "system_prompt": "Adım adım hesapla ve en sonda toplam ödenecek tutarı net şekilde Türkçe yaz.",
            "prompt": (
                "Sepette 1200 TL'lik gömlek, 1800 TL'lik pantolon ve 600 TL'lik tişört var. "
                "Kampanya: '3.000 TL ve üzeri alışverişte 400 TL anında indirim' uygulanıyor. "
                "Kargo kuralı: İndirim SONRASI sepet tutarı 3.250 TL altındaysa 120 TL kargo ekleniyor. "
                "Toplam ödenecek tutar kaç TL'dir?"
            ),
            "expect_json": False,
            "must_contain_any": ["3320", "3.320"],
            "must_not_contain": ["3200 tl öd", "3.200 tl öd"],
            "max_words": 120,
            "temperature": 0.0,
            "max_tokens": 280,
            "stream": True,
        },
        {
            "id": "nlu_hard_multi_negation_fabric_fit",
            "title": "Çoklu Olumsuzlama + Olumlu Şartları Ayırma",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["nlu", "negation", "json", "complex_schema"],
            "system_prompt": "Respond ONLY with a valid JSON object. No markdown.",
            "prompt": (
                'Mesaj: "Slim fit değil ama aşırı bol da olmasın, regular fit olsun. Polyester hariç, kırmızı ve sarı dışında erkek kazak arıyorum, 1500 altı."\n'
                'JSON: {"desired_fit": string, "excluded_fits": list, "excluded_fabrics": list, "excluded_colors": list, "max_price": int, "gender": string}'
            ),
            "expect_json": True,
            "required_keys": ["desired_fit", "excluded_fits", "excluded_fabrics", "excluded_colors", "max_price", "gender"],
            "expected_values": {"max_price": 1500},
            "json_contains_all_groups": {
                "desired_fit": [["regular"]],
                "excluded_fits": [["slim"]],
                "excluded_fabrics": [["polyester"]],
                "excluded_colors": [["kırmızı"], ["sarı"]],
                "gender": [["erkek"]],
            },
            "temperature": 0.0,
            "max_tokens": 240,
            "stream": True,
        },
        {
            "id": "nlu_hard_ambiguous_gender_gift",
            "title": "Alıcı Cinsiyetini Göndericiden Ayırma",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["nlu", "reasoning", "gender_disambiguation", "json"],
            "system_prompt": "Respond ONLY with a valid JSON object. No markdown.",
            "prompt": (
                'Mesaj: "Ben erkeğim ama sevgilime yıl dönümü için zarif siyah bir abiye elbise bakıyorum, 3000 TL altı."\n'
                'JSON: {"target_product_gender": "Kadın"|"Erkek", "category": string, "color": string, "max_price": int}'
            ),
            "expect_json": True,
            "required_keys": ["target_product_gender", "category", "color", "max_price"],
            "expected_values": {"target_product_gender": "Kadın", "max_price": 3000},
            "json_contains_any": {"category": ["elbise"], "color": ["siyah"]},
            "temperature": 0.0,
            "max_tokens": 160,
            "stream": True,
        },
        {
            "id": "nlu_hard_installment_comparison",
            "title": "Peşin vs Taksitli Fiyat Farkı Analizi",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["nlu", "math", "json"],
            "system_prompt": "Respond ONLY with a valid JSON object. No markdown.",
            "prompt": (
                "Bir kaban peşin 4000 TL, 6 taksitte aylık 750 TL. "
                'JSON: {"cash_total": int, "installment_total": int, "difference": int, "cheaper_option": "cash"|"installment"}'
            ),
            "expect_json": True,
            "required_keys": ["cash_total", "installment_total", "difference", "cheaper_option"],
            "key_types": {"cash_total": "int", "installment_total": "int", "difference": "int", "cheaper_option": "str"},
            "expected_values": {"cash_total": 4000, "installment_total": 4500, "difference": 500, "cheaper_option": "cash"},
            "temperature": 0.0,
            "max_tokens": 180,
            "stream": True,
        },
        {
            "id": "nlu_hard_constraint_conflict_resolution",
            "title": "Çelişkili Bütçe & Kumaş İsteğini Türkçe Çözme",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["nlu", "conflict_resolution", "turkish"],
            "system_prompt": "Sadece verilen bilgiye dayan, uydurma. Net, nazik ve sadece Türkçe yanıt ver.",
            "prompt": (
                "Katalogdaki tüm yün karışımlı kabanlar:\n"
                "- 4158329: Vizon Kruvaze Kaşe Kaban (%53 yün) - 6499.99 TL\n"
                "- 4144997: Vizon Atkılı Oversize Kaşe Kaban (%53 yün) - 4999.99 TL\n"
                'Kullanıcı: "1500 TL altı yün karışımlı kaşe kaban var mı?"\n'
                "En fazla 65 kelimede yanıtla."
            ),
            "expect_json": False,
            "must_contain_all_groups": [["yok", "bulunmuyor", "mevcut değil", "üzerinde"], ["4999", "4.999", "5000", "5.000"]],
            "max_words": 72,
            "temperature": 0.0,
            "max_tokens": 200,
            "stream": True,
        },
    ]

    return {
        "id": "turkish_ecomm_nlu",
        "order": 5,
        "name": "Türkçe NLU & E-Ticaret Mantığı",
        "description": "Argo/typo anlama, tekli/çoklu olumsuzlama, kampanya/kargo matematiği, katı JSON şemaları ve İngilizce sızıntısız Türkçe dil.",
        "target_route": "reasoning",
        "agent_role": "nlu",
        "cases": cases,
    }


def build_speed_efficiency_suite() -> dict[str, Any]:
    cases = [
        # --- EASY (4) ---
        {
            "id": "sp_easy_category_one_word",
            "title": "Tek Kelime Kategori Sınıflandırma",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["speed", "classification"],
            "system_prompt": "Output ONLY one word from: OUTERWEAR, TOPS, BOTTOMS, DRESS, ACCESSORY.",
            "prompt": "Su geçirmez kapüşonlu uzun yağmurluk",
            "expect_json": False,
            "must_contain_any": ["outerwear"],
            "max_words": 4,
            "temperature": 0.0,
            "max_tokens": 24,
            "stream": True,
        },
        {
            "id": "sp_easy_intent_one_word",
            "title": "Tek Kelime Niyet Etiketleme",
            "difficulty": "easy",
            "tier": "smoke",
            "tags": ["speed", "classification"],
            "system_prompt": "Output ONLY one word from: BUY, BROWSE, SUPPORT.",
            "prompt": "Siparişim 4 gündür kargoya verilmedi, iptal etmek istiyorum.",
            "expect_json": False,
            "must_contain_any": ["support"],
            "max_words": 4,
            "temperature": 0.0,
            "max_tokens": 24,
            "stream": True,
        },
        {
            "id": "sp_easy_gender_one_word",
            "title": "Tek Kelime Cinsiyet Etiketleme",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["speed", "classification"],
            "system_prompt": "Output ONLY one word from: KADIN, ERKEK, COCUK, BELIRSIZ.",
            "prompt": "Yüksek bel cigarette kumaş pantolon",
            "expect_json": False,
            "must_contain_any": ["kadın", "kadin"],
            "max_words": 4,
            "temperature": 0.0,
            "max_tokens": 24,
            "stream": True,
        },
        {
            "id": "sp_easy_route_one_word",
            "title": "Tek Kelime Ajan Yönlendirme",
            "difficulty": "easy",
            "tier": "full",
            "tags": ["speed", "routing"],
            "system_prompt": "Output ONLY one word from: SEARCH, OUTFIT, DIRECT.",
            "prompt": "Bu siyah etekle düğünde ne giyebilirim?",
            "expect_json": False,
            "must_contain_any": ["outfit"],
            "max_words": 4,
            "temperature": 0.0,
            "max_tokens": 24,
            "stream": True,
        },
        # --- MEDIUM (7) ---
        {
            "id": "sp_med_short_tr_summary",
            "title": "Kısa Türkçe Ürün Özeti (<=30 Kelime)",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["speed", "summary", "token_discipline"],
            "system_prompt": "Türkçe olarak çok kısa ve öz özetle.",
            "prompt": (
                "En fazla 30 kelimede özetle:\n"
                "Bu trençkot suya dayanıklı pamuk gabardin kumaştan üretilmiştir, çıkarılabilir bel kemeri sayesinde hem rahat hem klasik bir duruş sunar ve mevsim geçişlerinde günlük kullanıma uygundur."
            ),
            "expect_json": False,
            "must_contain_all_groups": [["trençkot"], ["suya", "su"], ["kemer"]],
            "max_words": 35,
            "temperature": 0.1,
            "max_tokens": 110,
            "stream": True,
        },
        {
            "id": "sp_med_three_tips",
            "title": "3 Kısa Kombin İpucu",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["speed", "conciseness"],
            "system_prompt": "Kısa, pratik ve sadece Türkçe yanıt ver.",
            "prompt": "Siyah slim fit gömlek ile kombin yapmak için tek satırlık tam 3 kısa ipucu yaz.",
            "expect_json": False,
            "max_words": 75,
            "temperature": 0.2,
            "max_tokens": 160,
            "stream": True,
            "judge_rubric": "Tam 3 adet kısa, pratik ve doğal Türkçe kombin ipucu vermeli, gereksiz giriş/kapanış gevezeliği yapmamalı.",
        },
        {
            "id": "sp_med_season_label",
            "title": "Tek Kelime Mevsim Etiketleme",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["speed", "classification"],
            "system_prompt": "Output ONLY one word from: YAZ, KIS, MEVSIMLIK, DORTMEVSIM.",
            "prompt": "Üç iplik şardonlu kalın kapüşonlu sweatshirt",
            "expect_json": False,
            "must_contain_any": ["kış", "kis"],
            "max_words": 4,
            "temperature": 0.0,
            "max_tokens": 24,
            "stream": True,
        },
        {
            "id": "sp_med_size_normalize_json",
            "title": "Hızlı Beden Normalizasyonu (JSON)",
            "difficulty": "medium",
            "tier": "smoke",
            "tags": ["speed", "json", "normalization"],
            "system_prompt": "Return ONLY compact JSON.",
            "prompt": 'Normalize size: "extra large beden" -> {"size": "XS"|"S"|"M"|"L"|"XL"|"XXL"|"Tek Beden"}',
            "expect_json": True,
            "required_keys": ["size"],
            "enum_values": {"size": ["XS", "S", "M", "L", "XL", "XXL", "Tek Beden"]},
            "expected_values": {"size": "XL"},
            "temperature": 0.0,
            "max_tokens": 40,
            "stream": True,
        },
        {
            "id": "sp_med_one_size_normalize_json",
            "title": "Hızlı Tek Beden Normalizasyonu",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["speed", "json", "normalization"],
            "system_prompt": "Return ONLY compact JSON.",
            "prompt": 'Normalize size: "standart one size" -> {"size": "XS"|"S"|"M"|"L"|"XL"|"XXL"|"Tek Beden"}',
            "expect_json": True,
            "required_keys": ["size"],
            "enum_values": {"size": ["XS", "S", "M", "L", "XL", "XXL", "Tek Beden"]},
            "expected_values": {"size": "Tek Beden"},
            "temperature": 0.0,
            "max_tokens": 40,
            "stream": True,
        },
        {
            "id": "sp_med_sentiment_one_word",
            "title": "Tek Kelime Duygu Etiketleme",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["speed", "classification"],
            "system_prompt": "Output ONLY one word from: POSITIVE, NEUTRAL, NEGATIVE.",
            "prompt": "Kumaşı ince geldi ama rengi fena değil, kararsız kaldım.",
            "expect_json": False,
            "must_contain_any": ["neutral"],
            "max_words": 4,
            "temperature": 0.0,
            "max_tokens": 24,
            "stream": True,
        },
        {
            "id": "sp_med_extract_product_id_fast",
            "title": "Hızlı ID Çıkarma",
            "difficulty": "medium",
            "tier": "full",
            "tags": ["speed", "extraction"],
            "system_prompt": "Return ONLY the numeric product ID, nothing else.",
            "prompt": "Önceki öneri: Uzun Kollu Blazer Ceket (3499.99 TL) [PRODUCT_IDS: 4104873, 4236625]. Kullanıcı ilk ürünün stoğunu soruyor.",
            "expect_json": False,
            "must_contain_any": ["4104873"],
            "must_not_contain": ["4236625"],
            "max_words": 4,
            "temperature": 0.0,
            "max_tokens": 24,
            "stream": True,
        },
        # --- HARD (5) ---
        {
            "id": "sp_hard_kids_guard_one_word",
            "title": "Yetişkin/Çocuk Filtre Koruma Etiketi",
            "difficulty": "hard",
            "tier": "smoke",
            "tags": ["speed", "classification", "anti_noise"],
            "system_prompt": "Output ONLY one word: ADULT or KIDS.",
            "prompt": "Çocuk > Kız Çocuk (5-14 Yaş) > Kaban — Fermuarlı Polar Kaban",
            "expect_json": False,
            "must_contain_any": ["kids"],
            "max_words": 4,
            "temperature": 0.0,
            "max_tokens": 24,
            "stream": True,
        },
        {
            "id": "sp_hard_compact_route_json",
            "title": "Düşük Tokenlı Katı Yönlendirme JSON",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["speed", "json", "routing"],
            "system_prompt": "Respond ONLY with minified JSON, no spaces or markdown.",
            "prompt": 'User: "bunun mavisini bul" -> {"route":"search"|"outfit"|"direct","ref_prev":true|false}',
            "expect_json": True,
            "required_keys": ["route", "ref_prev"],
            "key_types": {"route": "str", "ref_prev": "bool"},
            "enum_values": {"route": ["search", "outfit", "direct"]},
            "expected_values": {"route": "search", "ref_prev": True},
            "temperature": 0.0,
            "max_tokens": 45,
            "stream": True,
        },
        {
            "id": "sp_hard_clean_search_keywords",
            "title": "Gereksiz Sohbetten Temiz Arama Anahtar Kelimesi",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["speed", "token_discipline", "query_rewrite"],
            "system_prompt": "Sadece kısa Türkçe arama kelimesini yaz (en fazla 5 kelime). Açıklama ekleme.",
            "prompt": "Merhaba ya acaba hafta sonu için şöyle rahat bir erkek kadife pantolon bulabilir misiniz teşekkürler",
            "expect_json": False,
            "must_contain_all_groups": [["kadife"], ["pantolon"]],
            "must_not_contain": ["merhaba", "teşekkür", "acaba"],
            "max_words": 6,
            "temperature": 0.0,
            "max_tokens": 30,
            "stream": True,
        },
        {
            "id": "sp_hard_color_map_fast_json",
            "title": "Hızlı Katalog Renk Eşleme JSON",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["speed", "json", "color_grounding"],
            "system_prompt": "Return ONLY JSON. Pick closest color from: Siyah, Ekru, Kahve, Lacivert, Gri, Bordo, Antrasit, Vizon.",
            "prompt": 'User color: "koyu füme" -> {"color": string}',
            "expect_json": True,
            "required_keys": ["color"],
            "enum_values": {"color": ["Siyah", "Ekru", "Kahve", "Lacivert", "Gri", "Bordo", "Antrasit", "Vizon"]},
            "expected_values": {"color": "Antrasit"},
            "temperature": 0.0,
            "max_tokens": 40,
            "stream": True,
        },
        {
            "id": "sp_hard_oos_binary_flag",
            "title": "Hızlı Stok Durumu Tespiti",
            "difficulty": "hard",
            "tier": "full",
            "tags": ["speed", "classification", "grounding"],
            "system_prompt": "Output ONLY one word: AVAILABLE or UNAVAILABLE.",
            "prompt": 'Product: {"color": "Lacivert", "availability": "OutOfStock", "sizes": ["34", "36"]}',
            "expect_json": False,
            "must_contain_any": ["unavailable"],
            "max_words": 4,
            "temperature": 0.0,
            "max_tokens": 24,
            "stream": True,
        },
    ]

    return {
        "id": "speed_efficiency",
        "order": 6,
        "name": "Hız & Token Verimliliği",
        "description": "Fast route adayları için TTFT, gecikme, token disiplini, hızlı sınıflandırma ve normalizasyon.",
        "target_route": "fast",
        "agent_role": "fast",
        "cases": cases,
    }


def _validate_suite(suite: dict[str, Any]) -> None:
    cases = suite["cases"]
    if len(cases) < 16:
        raise AssertionError(f"{suite['id']}: en az 16 case beklendi, {len(cases)} bulundu.")
    smoke_cnt = sum(1 for c in cases if c["tier"] == "smoke")
    if smoke_cnt < 5:
        raise AssertionError(f"{suite['id']}: en az 5 smoke case beklendi, {smoke_cnt} bulundu.")


def _aliasize_case(case: dict[str, Any]) -> dict[str, Any]:
    """Rewrite real numeric catalog IDs inside a benchmark case to per-case short aliases (P1, P2, ...)."""
    real_to_alias: dict[str, str] = {}
    counter = 0

    def reg(real_id: str) -> str:
        nonlocal counter
        clean = str(real_id or "").strip()
        if not clean:
            return ""
        if clean not in real_to_alias:
            counter += 1
            real_to_alias[clean] = f"P{counter}"
        return real_to_alias[clean]

    def replace_known_ids(text: str) -> str:
        if not text or not real_to_alias:
            return text
        for real_id in sorted(real_to_alias.keys(), key=len, reverse=True):
            alias = real_to_alias[real_id]
            text = re.sub(rf"(?<!\w){re.escape(real_id)}(?!\w)", alias, text)
        return text

    c = json.loads(json.dumps(case, ensure_ascii=False))
    messages = c.get("messages")
    if isinstance(messages, list):
        # Pass 1: register IDs in chronological order from history & tool payloads
        for msg in messages:
            role = str(msg.get("role") or "")
            if role == "assistant":
                content = str(msg.get("content") or "")
                for m in re.finditer(r"\[PRODUCT_IDS:\s*([^\]]+)\]", content, re.IGNORECASE):
                    for tok in m.group(1).split(","):
                        t = tok.strip()
                        if t:
                            reg(t)
                for m in re.finditer(r"^- ([0-9A-Za-z]+) \|", content, re.MULTILINE):
                    reg(m.group(1))
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    if fn.get("name") == "get_product_details":
                        try:
                            args = json.loads(fn.get("arguments") or "{}")
                            if args.get("product_id"):
                                reg(str(args["product_id"]))
                        except json.JSONDecodeError:
                            pass
            elif role == "tool":
                try:
                    data = json.loads(msg.get("content") or "{}")
                except json.JSONDecodeError:
                    data = None
                if isinstance(data, dict):
                    if isinstance(data.get("products"), list):
                        for p in data["products"]:
                            if isinstance(p, dict) and p.get("id"):
                                reg(str(p["id"]))
                    elif isinstance(data.get("product"), dict):
                        prod = data["product"]
                        if prod.get("id"):
                            reg(str(prod["id"]))
                        for var in prod.get("variants") or []:
                            if isinstance(var, dict) and var.get("productId"):
                                reg(str(var["productId"]))

        if not real_to_alias:
            return c

        # Pass 2: rewrite messages using registered aliases
        for msg in messages:
            role = str(msg.get("role") or "")
            if role == "tool":
                try:
                    data = json.loads(msg.get("content") or "{}")
                except json.JSONDecodeError:
                    data = None
                if isinstance(data, dict):
                    if isinstance(data.get("products"), list):
                        for p in data["products"]:
                            if isinstance(p, dict) and p.get("id"):
                                p["id"] = reg(str(p["id"]))
                    elif isinstance(data.get("product"), dict):
                        prod = data["product"]
                        prod.pop("modelGroupId", None)
                        if prod.get("id"):
                            prod["id"] = reg(str(prod["id"]))
                        for var in prod.get("variants") or []:
                            if isinstance(var, dict) and var.get("productId"):
                                var["productId"] = reg(str(var["productId"]))
                    msg["content"] = json.dumps(data, ensure_ascii=False)
                continue
            if msg.get("content"):
                msg["content"] = replace_known_ids(str(msg["content"]))
            if role == "assistant":
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    if fn.get("name") == "get_product_details":
                        try:
                            args = json.loads(fn.get("arguments") or "{}")
                            if args.get("product_id"):
                                args["product_id"] = reg(str(args["product_id"]))
                                fn["arguments"] = json.dumps(args, ensure_ascii=False)
                        except json.JSONDecodeError:
                            pass

    if not real_to_alias:
        return c

    if c.get("prompt"):
        c["prompt"] = replace_known_ids(str(c["prompt"]))

    # Rewrite expected_tool args
    et = c.get("expected_tool")
    if isinstance(et, dict):
        av = et.get("arg_values")
        if isinstance(av, dict) and isinstance(av.get("product_id"), str) and av["product_id"] in real_to_alias:
            av["product_id"] = real_to_alias[av["product_id"]]
        anc = et.get("arg_not_contains")
        if isinstance(anc, dict) and isinstance(anc.get("query"), list):
            anc["query"] = [real_to_alias.get(x, x) for x in anc["query"]]

    # Rewrite product_ids_check
    pc = c.get("product_ids_check")
    if isinstance(pc, dict):
        for k in ("allowed_ids", "required_ids", "forbidden_ids"):
            if isinstance(pc.get(k), list):
                pc[k] = [real_to_alias.get(str(x), str(x)) for x in pc[k]]

    # Rewrite budget_check catalog_prices keys
    bc = c.get("budget_check")
    if isinstance(bc, dict) and isinstance(bc.get("catalog_prices"), dict):
        bc["catalog_prices"] = {
            real_to_alias.get(str(k), str(k)): v
            for k, v in bc["catalog_prices"].items()
        }

    return c


def _aliasize_suite(suite: dict[str, Any]) -> dict[str, Any]:
    out = dict(suite)
    out["cases"] = [_aliasize_case(c) for c in suite["cases"]]
    return out


def main() -> None:
    SUITES_DIR.mkdir(parents=True, exist_ok=True)
    catalog = KotonCatalog(CATALOG_CSV)

    shopping_prompt = _load_prompt_const("shopping_prompt.py", "SHOPPING_SYSTEM_PROMPT")
    live_system_prompt = "\n\n".join([
        shopping_prompt,
        catalog.colors_line,
        catalog.categories_line,
    ])

    suites = [
        _aliasize_suite(build_shopping_decisions_suite(live_system_prompt, catalog)),
        _aliasize_suite(build_search_tool_suite(live_system_prompt, catalog)),
        _aliasize_suite(build_outfit_suite(live_system_prompt, catalog)),
        _aliasize_suite(build_grounding_response_suite(live_system_prompt, catalog)),
    ]

    seen_ids: set[str] = set()
    for suite in suites:
        _validate_suite(suite)
        for case in suite["cases"]:
            if case["id"] in seen_ids:
                raise AssertionError(f"Duplicate case id: {case['id']}")
            seen_ids.add(case["id"])

    # Remove legacy toy suite JSONs
    removed: list[str] = []
    for legacy_name in LEGACY_SUITE_FILES:
        legacy_path = SUITES_DIR / legacy_name
        if legacy_path.exists():
            legacy_path.unlink()
            removed.append(legacy_name)

    # Write clean suite JSONs
    for suite in suites:
        out_path = SUITES_DIR / f"{suite['id']}.json"
        out_path.write_text(
            json.dumps(suite, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    total_cases = sum(len(s["cases"]) for s in suites)
    total_smoke = sum(sum(1 for c in s["cases"] if c["tier"] == "smoke") for s in suites)
    print(f"Koton catalog loaded: {len(catalog.rows)} rows, {len(catalog.colors)} active colors.")
    if removed:
        print(f"Removed legacy suites: {', '.join(removed)}")
    for s in suites:
        smoke_c = sum(1 for c in s["cases"] if c["tier"] == "smoke")
        print(f"  - {s['id']}.json ({s['target_route']}): {len(s['cases'])} cases ({smoke_c} smoke)")
    print(f"Total: {len(suites)} suites, {total_cases} cases ({total_smoke} smoke). All catalog IDs verified.")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Search bina.az for long-term apartment rentals in Baku near 20 Yanvar metro."""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from typing import Any

BASE = "https://bina.az"
GRAPHQL = f"{BASE}/graphql"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

PHOTO_NOTES = {
    "6336837": "Photos look newly finished and modern: open living/dining, light laminate, beige sofa, glossy hallway tiles, recessed lights. Best visual match. Ad also adds 45 AZN komendant.",
    "6343480": "Melissa Park courtyard looks new. Interior is clean but more traditional (busy wallpaper, mixed furniture) than strictly modern.",
    "6378631": "Empty bright room, light laminate, grey walls, modern chandelier — looks freshly renovated. Location text says Memar Əcəmi, next station after 20 Yanvar.",
    "6376381": "Bright unused-looking living/dining, light floors, modern sofa and dining set. Ad is closer to 8 Noyabr / Ceyhun Səlimov than the 20 Yanvar exit.",
    "6352872": "Furnished living/dining with laminate floors, LED spots, AC — contemporary and in good repair.",
    "6335980": "Clean and well kept, but classic/luxury style (damask wallpaper, ornate chairs) rather than minimal modern.",
    "6314575": "Recent renovation with track lighting, but traditional rug/dining set; 1st floor of a 5-storey köhnə tikili.",
}

SEARCH_FILTER = {
    "cityId": "1",
    "categoryId": "1",
    "locationIds": ["5"],  # 20 Yanvar
    "roomIds": ["3"],
    "priceTo": 800,
    "areaFrom": 75,
    "leased": True,
    "hasRepair": True,
}

# Phrases that suggest a freshly renovated, modern interior.
MODERN_PATTERNS = [
    (r"t[əe]z[əe]\s*t[əe]mir", 4, "təzə təmir"),
    (r"yeni\s*t[əe]mir", 4, "yeni təmir"),
    (r"t[əe]z[əe]c[əe]\s*t[əe]mir", 4, "təzəcə təmir"),
    (r"bu\s+yax[ıi]nl[ıi]qda\s*t[əe]mir", 3, "recently renovated"),
    (r"kapital\s*t[əe]mir", 3, "kapital təmir"),
    (r"evro\s*t[əe]mir|euro\s*repair|евро\s*ремонт", 3, "euro renovation"),
    (r"dizayner|designer|dizayn\s*layih", 3, "designer renovation"),
    (r"m[üu]asir", 3, "müasir"),
    (r"\bmodern\b", 3, "modern"),
    (r"tam\s*t[əe]mirli|[əe]la\s*t[əe]mirli", 2, "tam/əla təmirli"),
    (r"premium|l[üu]ks|luxury", 2, "premium/lüks"),
    (r"yeni\s*mebel|t[əe]z[əe]\s*mebel", 2, "yeni mebel"),
    (r"[əe][şs]yal[ıi]|mebell?[iı]|furniture", 1, "furnished"),
    (r"melissa\s*park|melisa\s*park|main\s*mtk", 2, "modern complex"),
]

NEW_BUILDING_BONUS = 2
OLD_BUILDING_PENALTY = 1
NEAR_METRO_PATTERN = re.compile(
    r"(?:metro(?:ya|suna)?|m\.)\s*(?:c[əe]mi\s*)?(\d+)\s*d[əe]qiq",
    re.I,
)
ROOMMATE_PATTERN = re.compile(
    r"otaq\s*yolda[sş][ıi]|roommate|otaq\s*verilir|ayr[ıi]\s*otaq|"
    r"1 n[əe]f[əe]r\s*(?:xan[ıi]m|b[əe]y)|xan[ıi]m\s*axtar[ıi]l|"
    r"o[gğ]lan\s*otaq|q[ıi]zlarla\s*ya[şs]",
    re.I,
)
DAILY_PATTERN = re.compile(r"g[üu]nl[üu]k|gunluk", re.I)
SALE_PATTERN = re.compile(r"sat[ıi]l[ıi]r|for\s*sale|sat[ıi][şs]a\s*[çc][ıi]xar", re.I)
UNUSED_NEW_REPAIR = re.compile(
    r"ya[şs]ay[ıi][şs]\s*olmay[ıi]b|kiray[əe]\s*verilm[əe]yib|"
    r"t[əe]mird[əe]n\s*[çc][ıi]x",
    re.I,
)


def request_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8"))


def request_text(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "az,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        return resp.read().decode("utf-8", errors="replace")


def graphql(query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"query": query}
    if variables is not None:
        payload["variables"] = variables
    result = request_json(GRAPHQL, payload)
    if result.get("errors"):
        raise RuntimeError(result["errors"][0]["message"])
    return result["data"]


def fetch_search_items() -> list[dict[str, Any]]:
    query = """
    query SearchRentals($filter: ItemFilter, $offset: Int) {
      items(filter: $filter, limit: 50, offset: $offset) {
        id
        rooms
        floor
        floors
        hasRepair
        updatedAt
        path
        area { value }
        location { id name slug }
        city { name }
        photos { thumbnail large }
      }
    }
    """
    items: list[dict[str, Any]] = []
    offset = 0
    while True:
        data = graphql(query, {"filter": SEARCH_FILTER, "offset": offset})
        batch = data["items"]
        items.extend(batch)
        if len(batch) < 50:
            break
        offset += 50
        time.sleep(0.15)
    return items


def fetch_item_details(item_id: str) -> dict[str, Any]:
    query = """
    query Item($id: ID!) {
      item(id: $id) {
        id
        title
        description
        rooms
        floor
        floors
        hasRepair
        updatedAt
        path
        address
        views
        contactName
        area { value }
        location { id name slug }
        city { name }
        category { id name slug title }
        photos { thumbnail large }
      }
    }
    """
    return graphql(query, {"id": item_id})["item"]


def parse_listing_cards(html: str) -> dict[str, dict[str, Any]]:
    cards: dict[str, dict[str, Any]] = {}
    for block in re.split(r'<div class="items-i"', html)[1:]:
        item_id = re.search(r'data-item-id="(\d+)"', block)
        if not item_id:
            continue
        iid = item_id.group(1)
        price_m = re.search(r'class="price-val">([^<]+)', block)
        area_m = re.search(r">(\d+(?:[.,]\d+)?)\s*m²<", block)
        floor_m = re.search(r">(\d+\s*/\s*\d+)\s*mərtəbə<", block)
        loc_m = re.search(r'class="location">([^<]+)', block)
        when_m = re.search(r'class="city_when">([^<]+)', block)
        alt_m = re.search(r'img alt="([^"]+)"', block)
        repaired = "<span>Təmirli</span>" in block
        agency = "Agentlik" in block
        img_m = re.search(r'data-src="(https://bina\.azstatic\.com/uploads/[^"]+)"', block)
        cards[iid] = {
            "price_azn": int(re.sub(r"[^\d]", "", price_m.group(1))) if price_m else None,
            "area_m2_card": float(area_m.group(1).replace(",", ".")) if area_m else None,
            "floor_label": floor_m.group(1).replace(" ", "") if floor_m else None,
            "location_card": unescape(loc_m.group(1)).strip() if loc_m else None,
            "posted": unescape(when_m.group(1)).strip() if when_m else None,
            "alt": unescape(alt_m.group(1)) if alt_m else None,
            "repaired_badge": repaired,
            "agency": agency,
            "card_photo": unescape(img_m.group(1)) if img_m else None,
        }
    return cards


def fetch_prices_from_listing_pages() -> dict[str, dict[str, Any]]:
    params = {
        "city_id": "1",
        "category_id": "1",
        "location_ids[]": "5",
        "room_ids[]": "3",
        "price_to": "800",
        "area_from": "75",
        "leased": "true",
    }
    merged: dict[str, dict[str, Any]] = {}
    page = 1
    while page <= 8:
        query = dict(params)
        if page > 1:
            query["page"] = str(page)
        url = f"{BASE}/items?{urllib.parse.urlencode(query)}"
        html = request_text(url)
        cards = parse_listing_cards(html)
        if not cards:
            break
        merged.update(cards)
        max_page = max([int(x) for x in re.findall(r"page=(\d+)", html)] or [page])
        if page >= max_page:
            break
        page += 1
        time.sleep(0.2)
    return merged


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def classify_listing(text: str) -> str:
    if SALE_PATTERN.search(text or ""):
        return "sale"
    if DAILY_PATTERN.search(text or ""):
        return "daily"
    if ROOMMATE_PATTERN.search(text or ""):
        return "roommate"
    return "whole_apartment"


def score_listing(item: dict[str, Any]) -> tuple[int, list[str]]:
    blob = " ".join(
        [
            item.get("title") or "",
            item.get("description") or "",
            item.get("category_name") or "",
            item.get("address") or "",
        ]
    )
    low = blob.lower()
    score = 0
    reasons: list[str] = []
    listing_type = classify_listing(blob)
    item["listing_type"] = listing_type

    if listing_type == "roommate":
        return -20, ["roommate share — not a full apartment"]
    if listing_type == "daily":
        return -20, ["daily rental — not long-term"]
    if listing_type == "sale":
        return -20, ["sale listing — not rent"]

    if item.get("has_repair"):
        score += 2
        reasons.append("təmirli")

    cat = (item.get("category_name") or "").lower()
    if "yeni tikili" in cat:
        score += NEW_BUILDING_BONUS
        reasons.append("yeni tikili")
    elif "köhnə tikili" in cat or "kohne tikili" in cat:
        score -= OLD_BUILDING_PENALTY
        reasons.append("köhnə tikili")

    for pattern, points, label in MODERN_PATTERNS:
        if re.search(pattern, low, re.I):
            score += points
            reasons.append(label)

    if UNUSED_NEW_REPAIR.search(low):
        score += 3
        reasons.append("fresh repair / unused")

    metro = NEAR_METRO_PATTERN.search(low)
    if metro:
        minutes = int(metro.group(1))
        if minutes <= 5:
            score += 2
            reasons.append(f"{minutes} dəq metro")
        elif minutes <= 10:
            score += 1
            reasons.append(f"{minutes} dəq metro")

    price = item.get("price_azn")
    if price is not None and 500 <= price <= 700:
        score += 1
        reasons.append("≤700 AZN")
    if price is not None and price < 400:
        score -= 4
        reasons.append("price looks too low for a full 3-room unit")

    if item.get("area_m2") and item["area_m2"] >= 90:
        score += 1
        reasons.append("≥90 m²")

    return score, reasons


def compact_description(text: str, limit: int = 420) -> str:
    clean = normalize_text(unescape(text or ""))
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


def build_report(items: list[dict[str, Any]], generated_at: str) -> str:
    whole = [i for i in items if i.get("listing_type") == "whole_apartment"]
    roommates = [i for i in items if i.get("listing_type") == "roommate"]
    daily = [i for i in items if i.get("listing_type") == "daily"]
    sales = [i for i in items if i.get("listing_type") == "sale"]
    strong = [i for i in whole if i["score"] >= 6]
    good = [i for i in whole if 3 <= i["score"] < 6]
    lines = [
        "# Baku rental search — 20 Yanvar metro",
        "",
        f"Generated: {generated_at}",
        "Source: [bina.az](https://bina.az)",
        "",
        "## Search criteria",
        "",
        "- Location: near **20 Yanvar** metro (bina.az location filter)",
        "- Type: apartment, long-term rent (`kirayə`)",
        "- Rooms: **3**",
        "- Area: **≥ 75 m²**",
        "- Price: **≤ 800 AZN / month**",
        "- Condition: **təmirli**, ranked for new/modern renovation",
        "- Excluded: roommate shares, daily (`günlük`) ads, and sale (`satılır`) ads",
        "",
        "## Summary",
        "",
        f"- Ads matching hard filters: **{len(items)}**",
        f"- Whole apartments (not a room share): **{len(whole)}**",
        f"- Roommate/share ads skipped: **{len(roommates)}**",
        f"- Daily-rental ads skipped: **{len(daily)}**",
        f"- Sale ads skipped: **{len(sales)}**",
        f"- Strong modern / new-repair matches (score ≥ 6): **{len(strong)}**",
        f"- Decent matches (score 3–5): **{len(good)}**",
        "",
        "Open search: "
        "[3-room rentals near 20 Yanvar, ≥75 m², ≤800 AZN]"
        "(https://bina.az/baki/20-yanvar/kiraye/menziller/3-otaqli?area_from=75&price_to=800)",
        "",
        "## Top recommendations",
        "",
        "Ranked by renovation/modern keywords, new building, metro walking time, size, and price. "
        "Photos and wording on bina.az can be staged; visit in person before paying a deposit.",
        "",
    ]

    top = whole[:12]
    if not top:
        lines.append("No whole-apartment listings matched the filters at search time.")
        return "\n".join(lines) + "\n"

    first = top[0]
    start = (
        f"**Start here:** [{first.get('price_azn')} AZN, {first.get('area_m2'):g} m², "
        f"{first.get('category_name')}]({first['url']})"
    )
    if len(top) > 1:
        second = top[1]
        start += (
            f" · backup: [{second.get('price_azn')} AZN, {second.get('area_m2'):g} m²]"
            f"({second['url']})"
        )
    lines += [start, ""]

    lines += [
        "| Rank | Price | Area | Floor | Building | Score | Listing |",
        "| ---: | ---: | ---: | --- | --- | ---: | --- |",
    ]
    for idx, item in enumerate(top, start=1):
        floor = f"{item.get('floor')}/{item.get('floors')}" if item.get("floor") else "—"
        area = f"{item['area_m2']:g} m²" if item.get("area_m2") else "—"
        price = f"{item['price_azn']} AZN" if item.get("price_azn") is not None else "—"
        building = item.get("category_name") or "—"
        url = item["url"]
        lines.append(
            f"| {idx} | {price} | {area} | {floor} | {building} | {item['score']} | "
            f"[#{item['id']}]({url}) |"
        )

    lines += ["", "## Listing details", ""]
    for idx, item in enumerate(top, start=1):
        reasons = ", ".join(item.get("reasons") or []) or "təmirli"
        posted = item.get("posted") or item.get("updated_at") or "—"
        address = item.get("address") or item.get("location_name") or "20 Yanvar"
        lines += [
            f"### {idx}. {item.get('title') or ('Listing ' + item['id'])}",
            "",
            f"- **Price:** {item.get('price_azn')} AZN / month",
            f"- **Area:** {item.get('area_m2')} m² · **Rooms:** {item.get('rooms')} · "
            f"**Floor:** {item.get('floor')}/{item.get('floors')}",
            f"- **Building:** {item.get('category_name') or '—'} · **Repair:** "
            f"{'təmirli' if item.get('has_repair') else 'unknown'}",
            f"- **Address:** {address}",
            f"- **Why it ranked:** {reasons}",
            f"- **Updated:** {posted}",
            f"- **Link:** {item['url']}",
        ]
        photo_note = PHOTO_NOTES.get(str(item["id"]))
        if photo_note:
            lines += ["", f"- **Photo check:** {photo_note}"]
        lines += [
            "",
            compact_description(item.get("description") or "No description."),
            "",
        ]
        photos = item.get("photos") or []
        if photos:
            lines.append(f"![listing {item['id']}]({photos[0]})")
            lines.append("")

    lines += [
        "## Notes",
        "",
        "- Agency listings often add a service fee (commonly 20–50% of one month).",
        "- Confirm the unit is still available; ads are bumped and reused.",
        "- “Looks modern” is inferred from listing text, building type, and sample photos.",
        "- A 3-room repaired apartment near 20 Yanvar at ≤800 AZN is the tight end of the market; many ads sit at exactly 800 AZN.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    out_dir = Path(__file__).resolve().parent / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    search_items = fetch_search_items()
    cards = fetch_prices_from_listing_pages()

    detailed: list[dict[str, Any]] = []
    for idx, raw in enumerate(search_items, start=1):
        item_id = str(raw["id"])
        details = fetch_item_details(item_id)
        card = cards.get(item_id, {})
        photos = [
            p.get("large") or p.get("thumbnail")
            for p in (details.get("photos") or raw.get("photos") or [])
            if p.get("large") or p.get("thumbnail")
        ]
        item = {
            "id": item_id,
            "url": f"{BASE}{details.get('path') or raw.get('path') or f'/items/{item_id}'}",
            "title": details.get("title"),
            "description": details.get("description") or "",
            "rooms": details.get("rooms") or raw.get("rooms"),
            "area_m2": (details.get("area") or raw.get("area") or {}).get("value"),
            "floor": details.get("floor") or raw.get("floor"),
            "floors": details.get("floors") or raw.get("floors"),
            "has_repair": bool(details.get("hasRepair") if details.get("hasRepair") is not None else raw.get("hasRepair")),
            "category_name": (details.get("category") or {}).get("name"),
            "address": normalize_text(details.get("address") or ""),
            "location_name": (details.get("location") or raw.get("location") or {}).get("name"),
            "price_azn": card.get("price_azn"),
            "posted": card.get("posted"),
            "agency": card.get("agency", False),
            "views": details.get("views"),
            "updated_at": details.get("updatedAt") or raw.get("updatedAt"),
            "photos": photos[:6],
        }
        score, reasons = score_listing(item)
        item["score"] = score
        item["reasons"] = reasons
        detailed.append(item)
        if idx % 20 == 0:
            time.sleep(0.15)

    detailed.sort(
        key=lambda row: (
            -row["score"],
            row.get("price_azn") is None,
            row.get("price_azn") or 10_000,
            -(row.get("area_m2") or 0),
        )
    )

    payload = {
        "generated_at": generated_at,
        "criteria": {
            "city": "Baku",
            "metro": "20 Yanvar",
            "rooms": 3,
            "min_area_m2": 75,
            "max_price_azn": 800,
            "repaired": True,
            "modern_preferred": True,
        },
        "search_url": (
            "https://bina.az/baki/20-yanvar/kiraye/menziller/3-otaqli"
            "?area_from=75&price_to=800"
        ),
        "count": len(detailed),
        "listings": detailed,
    }
    json_path = out_dir / "latest.json"
    report_path = out_dir / "REPORT.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.write_text(build_report(detailed, generated_at), encoding="utf-8")
    print(f"Wrote {len(detailed)} listings to {json_path}")
    print(f"Wrote report to {report_path}")
    print("Top whole-apartment matches:")
    whole = [row for row in detailed if row.get("listing_type") == "whole_apartment"]
    for row in whole[:8]:
        print(
            f"  {row['score']:2d}  {row.get('price_azn')} AZN  {row.get('area_m2')} m²  "
            f"{row.get('category_name')}  {row['url']}  {', '.join(row['reasons'][:5])}"
        )


if __name__ == "__main__":
    main()

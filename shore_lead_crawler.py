#!/usr/bin/env python3
"""
Shore Lead Crawler - Find local business opportunities by scoring web presence quality.

Two modes:
  --mode scrape  (default) Free. Scrapes Yelp search results for business discovery.
  --mode api     Requires a Google Places API key. More data, costs money.

Both modes score each business's website for quality signals (mobile, SSL, booking, etc).

Usage:
    python shore_lead_crawler.py
    python shore_lead_crawler.py --towns "Ocean City NJ,Sea Isle City NJ"
    python shore_lead_crawler.py --category restaurant --limit 5
    python shore_lead_crawler.py --mode api --api-key YOUR_KEY

Output: leads_scored.csv with all businesses ranked by opportunity score.
"""

import argparse
import csv
import hashlib
import json
import os
import re
import ssl
import socket
import sys
import time


def log(msg: str):
    """Print with unicode error handling for Windows console."""
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        print(msg.encode("ascii", errors="replace").decode(), flush=True)
from datetime import datetime
from urllib.parse import urlparse, quote_plus

import requests
from bs4 import BeautifulSoup
from ddgs import DDGS

# ── Configuration ────────────────────────────────────────────────────────────

DEFAULT_TOWNS = [
    "Ocean City NJ",
    "Sea Isle City NJ",
    "Avalon NJ",
    "Stone Harbor NJ",
    "Strathmere NJ",
    "Upper Township NJ",
    "Somers Point NJ",
    "Margate City NJ",
]

BUSINESS_CATEGORIES = [
    "restaurant",
    "hotel",
    "vacation rental",
    "real estate agency",
    "retail store",
    "surf shop",
    "amusement park",
    "ice cream shop",
    "property management",
    "marina",
    "bicycle rental",
    "gym",
    "salon",
    "auto repair",
    "dentist",
    "plumber",
    "electrician",
]

# Keywords in reviews that signal pain points you can solve
PAIN_KEYWORDS = [
    "website", "online", "book", "booking", "reservation", "wait",
    "slow", "app", "system", "schedule", "appointment", "phone",
    "call", "email", "respond", "update", "outdated", "old",
    "confusing", "difficult", "impossible", "frustrat",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}


# ── Scrape-based Discovery (free, no API key) ──────────────────────────────

# Aggregator/directory domains to filter out — we want actual business sites
SKIP_DOMAINS = [
    # Directories & aggregators
    "yelp.com", "tripadvisor.com", "yellowpages.com", "facebook.com",
    "google.com", "mapquest.com", "grubhub.com", "doordash.com",
    "ubereats.com", "opentable.com", "angi.com", "homeadvisor.com",
    "thumbtack.com", "nextdoor.com", "bbb.org", "manta.com",
    "superpages.com", "citysearch.com", "foursquare.com",
    # Social
    "instagram.com", "twitter.com", "tiktok.com", "linkedin.com",
    "wikipedia.org", "reddit.com", "youtube.com", "pinterest.com",
    # Listicle / guide / media sites
    "restaurantji.com", "restaurantguru.com", "eater.com", "tastingtable.com",
    "timeout.com", "thrillist.com", "zagat.com", "bestplaces.net", "niche.com",
    "visitnjshore.com", "oceancityvacation.com", "oceancity.guide",
    "patch.com", "nj.com", "pressofatlanticcity.com", "njmom.com",
    "visitnj.org", "agreatertown.com",
    # Menu / delivery / coupon aggregators
    "menupix.com", "menuism.com", "allmenus.com", "zmenu.com",
    "groupon.com", "retailmenot.com",
    "untappd.com", "ratebeer.com", "beeradvocate.com",
    # Travel / booking / rental aggregators
    "expedia.com", "hotels.com", "booking.com", "vrbo.com", "airbnb.com",
    "marriott.com", "hilton.com", "ihg.com", "kayak.com", "trivago.com",
    # Real estate aggregators
    "zillow.com", "trulia.com", "realtor.com", "redfin.com",
    "hotpads.com", "apartments.com", "jamesedition.com",
    # National chains / big corporate
    "ronjonsurfshop.com", "goodyear.com", "mygym.com",
    "benjerry.com", "surfline.com",
    # Auto / shopping aggregators
    "truecar.com", "carfax.com", "autotrader.com", "cars.com",
    # Health / service aggregators
    "health.usnews.com", "healthgrades.com", "zocdoc.com", "vitals.com",
    "bestarcades.org", "bestamusementparks.org",
    # Radio / news / blogs
    "sojo1049.com", "wfpg.com", "whyy.org", "6abc.com", "nbcphiladelphia.com",
    "phillyvoice.com", "phillymag.com", "njfamily.com",
    # General aggregators / directories
    "beachtimefun.com", "seaislecityguide.weebly.com", "allbiz.com",
    "chamberofcommerce.com", "merchantcircle.com", "doggroomerdirectory.com",
    "storeboard.com", "hotfrog.com", "ezlocal.com",
    "dandb.com", "dnb.com", "zoominfo.com",
    "bing.com", "yandex.org.kz", "audizine.com",
]


def discover_businesses(category: str, town: str) -> list[dict]:
    """Use DuckDuckGo search API to find local businesses with websites."""
    # Use targeted queries to find actual business websites, not listicles
    queries = [
        f"{category} {town}",
        f"{category} near {town} website",
    ]
    results = []
    seen_domains = set()
    ddg = DDGS()

    ddg_results = []
    for q in queries:
        try:
            ddg_results.extend(ddg.text(q, max_results=12))
        except Exception as e:
            log(f"    DDG search failed for '{q}': {e}")
        time.sleep(0.5)

    for r in ddg_results:
        href = r.get("href", "")
        title = r.get("title", "")

        if not href.startswith("http"):
            continue

        # Filter out aggregator sites
        if any(d in href for d in SKIP_DOMAINS):
            continue

        # Dedupe by domain
        domain = urlparse(href).netloc.replace("www.", "")
        if domain in seen_domains:
            continue
        seen_domains.add(domain)

        # Clean up the title to get a business name
        # Remove common suffixes like " | Ocean City NJ" or " - Home"
        name = re.split(r'\s*[|\-–—]\s*', title)[0].strip()
        if not name or len(name) < 2:
            name = title[:80]

        biz_id = hashlib.md5(f"{name}|{domain}".encode()).hexdigest()
        results.append({
            "biz_id": biz_id,
            "name": name,
            "address": town,
            "rating": 0,
            "review_count": 0,
            "phone": "",
            "yelp_url": "",
            "website": href,
            "location": town,
            "category": category,
            "source": "ddg",
        })

    return results


# ── Google Places API Discovery (paid, more data) ──────────────────────────

def search_places(api_key: str, query: str, location: str) -> list[dict]:
    """Search Google Places for businesses matching query in a location."""
    url = "https://maps.googleapis.com/maps/api/place/textsearch/json"
    results = []
    params = {"query": f"{query} in {location}", "key": api_key}

    while True:
        resp = requests.get(url, params=params, timeout=15)
        data = resp.json()

        if data.get("status") not in ("OK", "ZERO_RESULTS"):
            log(f"  ! API error for '{query}' in {location}: {data.get('status')}")
            break

        for place in data.get("results", []):
            results.append({
                "biz_id": place["place_id"],
                "name": place.get("name", ""),
                "address": place.get("formatted_address", ""),
                "rating": place.get("rating", 0),
                "review_count": place.get("user_ratings_total", 0),
                "types": ", ".join(place.get("types", [])),
                "location": location,
                "category": query,
                "source": "google-api",
            })

        next_token = data.get("next_page_token")
        if not next_token:
            break
        params = {"pagetoken": next_token, "key": api_key}
        time.sleep(2)

    return results


def get_place_details(api_key: str, place_id: str) -> dict:
    """Get detailed info for a place including website and reviews."""
    url = "https://maps.googleapis.com/maps/api/place/details/json"
    params = {
        "place_id": place_id,
        "fields": "website,url,formatted_phone_number,opening_hours,reviews",
        "key": api_key,
    }
    resp = requests.get(url, params=params, timeout=15)
    data = resp.json()
    if data.get("status") != "OK":
        return {}
    return data.get("result", {})


# ── Website Quality Scoring ──────────────────────────────────────────────────

def check_ssl(domain: str) -> bool:
    """Check if a domain has a valid SSL certificate."""
    try:
        ctx = ssl.create_default_context()
        with ctx.wrap_socket(socket.socket(), server_hostname=domain) as s:
            s.settimeout(5)
            s.connect((domain, 443))
        return True
    except Exception:
        return False


def score_website(url: str) -> dict:
    """Analyze a website and return quality signals + score."""
    scores = {
        "has_website": False,
        "has_ssl": False,
        "is_mobile_friendly": False,
        "has_modern_stack": False,
        "has_booking_system": False,
        "has_social_links": False,
        "page_loads": False,
        "site_score": 0,  # 0-100, higher = better site = LESS opportunity
        "notes": [],
    }

    if not url:
        scores["notes"].append("NO WEBSITE - huge opportunity")
        return scores

    scores["has_website"] = True

    # Check SSL
    try:
        domain = urlparse(url).netloc
        scores["has_ssl"] = check_ssl(domain)
        if not scores["has_ssl"]:
            scores["notes"].append("No SSL certificate")
            scores["site_score"] += 10
    except Exception:
        pass

    # Fetch the page
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10, allow_redirects=True)
        if resp.status_code in (403, 429, 406):
            # Site blocks scrapers — it's probably a real, functional website
            # Don't penalize it, just mark it as "couldn't analyze"
            scores["page_loads"] = True
            scores["is_mobile_friendly"] = True  # Assume modern if blocking bots
            scores["has_modern_stack"] = True
            scores["site_score"] += 50  # Assume decent site
            scores["notes"].append(f"Site blocks bots (HTTP {resp.status_code}) - likely functional")
            return scores
        if resp.status_code != 200:
            scores["notes"].append(f"Site returns HTTP {resp.status_code}")
            return scores
        scores["page_loads"] = True
    except requests.exceptions.Timeout:
        scores["notes"].append("Site timeout - possibly overloaded")
        scores["site_score"] += 20  # Exists but slow
        return scores
    except Exception as e:
        scores["notes"].append(f"Site unreachable: {type(e).__name__}")
        return scores

    html = resp.text
    soup = BeautifulSoup(html, "html.parser")

    # Mobile-friendliness (viewport meta tag)
    viewport = soup.find("meta", attrs={"name": "viewport"})
    if viewport:
        scores["is_mobile_friendly"] = True
        scores["site_score"] += 15
    else:
        scores["notes"].append("Not mobile-friendly (no viewport meta)")

    # Modern tech stack signals
    modern_signals = [
        "react", "vue", "angular", "next", "nuxt", "svelte",
        "tailwind", "bootstrap-5", "webpack", "vite",
    ]
    html_lower = html.lower()
    if any(sig in html_lower for sig in modern_signals):
        scores["has_modern_stack"] = True
        scores["site_score"] += 20
    else:
        old_signals = ["<table" in html_lower and "width=" in html_lower,
                       "<font" in html_lower,
                       "<marquee" in html_lower,
                       "<center" in html_lower and "<table" in html_lower,
                       "frontpage" in html_lower,
                       "dreamweaver" in html_lower]
        if any(old_signals):
            scores["notes"].append("Very outdated HTML (tables/font/marquee)")

    # Booking / scheduling system
    booking_signals = [
        "book now", "reserve", "schedule", "appointment",
        "calendly", "acuity", "booksy", "opentable", "resy",
        "square appointments", "mindbody", "vagaro",
    ]
    if any(sig in html_lower for sig in booking_signals):
        scores["has_booking_system"] = True
        scores["site_score"] += 15
    else:
        scores["notes"].append("No online booking/scheduling found")

    # Social media links
    social_domains = ["facebook.com", "instagram.com", "twitter.com",
                      "tiktok.com", "linkedin.com", "youtube.com"]
    social_count = sum(1 for s in social_domains if s in html_lower)
    if social_count >= 2:
        scores["has_social_links"] = True
        scores["site_score"] += 10
    else:
        scores["notes"].append(f"Weak social presence ({social_count} links)")

    # General quality signals
    if soup.find("meta", attrs={"name": "description"}):
        scores["site_score"] += 5
    else:
        scores["notes"].append("Missing meta description (bad SEO)")

    if "gtag" in html_lower or "analytics" in html_lower or "gtm" in html_lower:
        scores["site_score"] += 5

    if len(html) < 5000:
        scores["notes"].append("Very small page - likely minimal content")

    return scores


# ── Review Analysis ──────────────────────────────────────────────────────────

def analyze_reviews(reviews: list[dict]) -> dict:
    """Analyze reviews for pain points and opportunity signals."""
    result = {
        "pain_point_count": 0,
        "pain_snippets": [],
        "avg_rating": 0,
        "review_count": len(reviews),
    }

    if not reviews:
        return result

    ratings = []
    for review in reviews:
        text = review.get("text", "").lower()
        rating = review.get("rating", 0)
        ratings.append(rating)

        if rating <= 3:
            for keyword in PAIN_KEYWORDS:
                if keyword in text:
                    idx = text.index(keyword)
                    start = max(0, idx - 40)
                    end = min(len(text), idx + 60)
                    snippet = text[start:end].strip()
                    result["pain_snippets"].append(f"({rating}*) ...{snippet}...")
                    result["pain_point_count"] += 1
                    break

    result["avg_rating"] = round(sum(ratings) / len(ratings), 1) if ratings else 0
    return result


# ── Opportunity Scoring ──────────────────────────────────────────────────────

def calculate_opportunity_score(website_data: dict, review_data: dict, biz: dict) -> int:
    """
    Calculate overall opportunity score (0-100).
    Higher = MORE opportunity (worse current state = better lead for you).
    """
    score = 50

    if not website_data["has_website"]:
        score += 30

    site_quality = website_data["site_score"]
    score += max(0, (50 - site_quality) // 2)

    if website_data["has_website"] and not website_data["is_mobile_friendly"]:
        score += 10
    if website_data["has_website"] and not website_data["has_booking_system"]:
        score += 8
    if website_data["has_website"] and not website_data["has_ssl"]:
        score += 7
    if not website_data["has_social_links"]:
        score += 5

    if review_data["pain_point_count"] > 0:
        score += min(15, review_data["pain_point_count"] * 5)

    if biz.get("review_count", 0) > 20 and score > 55:
        score += 5

    return min(100, max(0, score))


# ── Main Crawler ─────────────────────────────────────────────────────────────

def run_crawler(mode: str, towns: list[str], categories: list[str],
                output_file: str = "leads_scored.csv", limit: int = 0,
                api_key: str = ""):
    """Main crawler loop. Supports 'scrape' (free) and 'api' (paid) modes."""

    log(f"\n  Shore Lead Crawler")
    log(f"   Mode: {mode}")
    log(f"   Towns: {', '.join(towns)}")
    log(f"   Categories: {len(categories)}")
    log(f"   Output: {output_file}\n")

    # ── Step 1: Discover businesses ──
    all_businesses = {}

    if mode == "api":
        if not api_key:
            log("  ERROR: --api-key required for API mode")
            sys.exit(1)
        for town in towns:
            for category in categories:
                log(f"  [search] {category} in {town}")
                places = search_places(api_key, category, town)
                for p in places:
                    if p["biz_id"] not in all_businesses:
                        all_businesses[p["biz_id"]] = p
                time.sleep(0.5)

    else:  # scrape mode
        for town in towns:
            for category in categories:
                log(f"  [scrape] {category} in {town}")
                businesses = discover_businesses(category, town)
                log(f"           found {len(businesses)}")
                for biz in businesses:
                    if biz["biz_id"] not in all_businesses:
                        all_businesses[biz["biz_id"]] = biz
                time.sleep(1.5)  # Be polite

    log(f"\n  Found {len(all_businesses)} unique businesses\n")

    if not all_businesses:
        log("  No businesses found. Try different towns/categories or check your connection.")
        return

    if limit:
        biz_ids = list(all_businesses.keys())[:limit]
        all_businesses = {k: all_businesses[k] for k in biz_ids}
        log(f"  Limited to {limit} for testing\n")

    # ── Step 2: Enrich + Score ──
    leads = []
    total = len(all_businesses)
    for i, (biz_id, biz) in enumerate(all_businesses.items(), 1):
        log(f"  [{i}/{total}] {biz['name'][:50]}")

        website_url = ""
        reviews = []
        phone = biz.get("phone", "")
        maps_url = ""

        if mode == "api":
            details = get_place_details(api_key, biz_id)
            website_url = details.get("website", "")
            reviews = details.get("reviews", [])
            phone = details.get("formatted_phone_number", phone)
            maps_url = details.get("url", "")
        else:
            # Scrape mode: website URL comes from discovery step
            website_url = biz.get("website", "")

        # Score the actual website
        if website_url:
            log(f"           scoring {website_url[:60]}...")
        website_data = score_website(website_url)

        # Analyze reviews
        review_data = analyze_reviews(reviews)

        # Calculate opportunity
        opp_score = calculate_opportunity_score(website_data, review_data, biz)

        leads.append({
            "opportunity_score": opp_score,
            "name": biz["name"],
            "category": biz["category"],
            "town": biz["location"],
            "address": biz["address"],
            "phone": phone,
            "website": website_url,
            "yelp_url": biz.get("yelp_url", ""),
            "google_maps": maps_url,
            "rating": biz["rating"],
            "review_count": biz["review_count"],
            "has_website": website_data["has_website"],
            "has_ssl": website_data["has_ssl"],
            "mobile_friendly": website_data["is_mobile_friendly"],
            "modern_stack": website_data["has_modern_stack"],
            "has_booking": website_data["has_booking_system"],
            "has_social": website_data["has_social_links"],
            "site_quality_score": website_data["site_score"],
            "pain_points_in_reviews": review_data["pain_point_count"],
            "pain_snippets": " | ".join(review_data["pain_snippets"][:3]),
            "notes": " | ".join(website_data["notes"]),
        })

        time.sleep(0.3)

    # ── Step 3: Output ──
    leads.sort(key=lambda x: x["opportunity_score"], reverse=True)

    with open(output_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=leads[0].keys() if leads else [])
        writer.writeheader()
        writer.writerows(leads)

    log(f"\n{'='*70}")
    log(f"  TOP 15 LEADS (sorted by opportunity score)")
    log(f"{'='*70}\n")
    for lead in leads[:15]:
        icon = "##" if lead["opportunity_score"] >= 70 else ">>" if lead["opportunity_score"] >= 55 else "--"
        log(f"  {icon} [{lead['opportunity_score']:>3}] {lead['name']}")
        log(f"       {lead['town']} | {lead['category']}")
        if lead["website"]:
            log(f"       Web: {lead['website'][:70]}")
        if lead["notes"]:
            log(f"       Issues: {lead['notes'][:80]}")
        if lead["pain_snippets"]:
            log(f"       Reviews: {lead['pain_snippets'][:80]}")
        log("")

    log(f"  Full results saved to: {output_file}")
    log(f"     Total leads: {len(leads)}")
    log(f"     Hot leads (70+): {sum(1 for l in leads if l['opportunity_score'] >= 70)}")
    log(f"     Warm leads (55-69): {sum(1 for l in leads if 55 <= l['opportunity_score'] < 70)}")
    log("")


# ── CLI ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Shore Lead Crawler - Find local business opportunities"
    )
    parser.add_argument("--mode", choices=["scrape", "api"], default="scrape",
                        help="Discovery mode: 'scrape' (free) or 'api' (needs key)")
    parser.add_argument("--api-key", default="",
                        help="Google Places API key (only needed for --mode api)")
    parser.add_argument("--towns", default=None,
                        help="Comma-separated list of towns (default: OC + nearby)")
    parser.add_argument("--category", default=None,
                        help="Single category to search (default: all)")
    parser.add_argument("--output", default="leads_scored.csv",
                        help="Output CSV filename")
    parser.add_argument("--limit", type=int, default=0,
                        help="Limit businesses to score (for testing)")

    args = parser.parse_args()

    towns = [t.strip() for t in args.towns.split(",")] if args.towns else DEFAULT_TOWNS
    categories = [args.category] if args.category else BUSINESS_CATEGORIES

    run_crawler(args.mode, towns, categories, args.output, args.limit, args.api_key)


if __name__ == "__main__":
    main()

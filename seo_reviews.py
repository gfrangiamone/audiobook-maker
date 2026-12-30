"""SEO assets for the user reviews/feedback section.

Builds, per request, a JSON-LD block with AggregateRating + Review[] entries
and a visible HTML block listing the most recent approved reviews. These
together unlock Google review rich snippets (⭐ in SERP) and give AI search
engines (ChatGPT, Perplexity, Google AI Overview) citable, dated evidence
of real user feedback.

Cost: O(n) over approved reviews (the public list is capped at 50 server-side),
typically well under 1 ms — safe to run on every page request.
"""
from __future__ import annotations

import html as _html
import re
from datetime import datetime, timezone

import community_store
import seo_ld as _seo_ld
from i18n import load as _i18n_load, pick as _i18n_pick


def _t(lang: str) -> dict:
    """Etichette della sezione recensioni (`reviews_*` di i18n/site_pages.json)."""
    return _i18n_pick(_i18n_load("site_pages"), lang)


# Visible block + JSON-LD review[] cap. Higher counts bloat the page without
# extra ranking benefit (Google only previews ~3-5 in rich results).
_MAX_REVIEWS = 10


def _stars_html(rating: int) -> str:
    rating = max(0, min(5, int(rating or 0)))
    return ("★" * rating) + ("☆" * (5 - rating))


def _localized_comment(item: dict, lang: str) -> str:
    """Pick the comment text in the requested UI language; if missing, fall
    back to the English translation, and only then to the original source
    text. Empty if the user left the comment blank (rating-only)."""
    i18n = item.get("comment_i18n") or {}
    text = (i18n.get(lang) or "").strip()
    if text:
        return text
    if lang != "en":
        en_text = (i18n.get("en") or "").strip()
        if en_text:
            return en_text
    return (item.get("comment") or "").strip()


def build_reviews(lang: str) -> dict:
    """Build review SEO assets for the given UI language.

    Returns a dict with keys:
      - ld_block:   '<script type="application/ld+json">…</script>' string
                    containing AggregateRating + Review[]. Empty string if
                    there are no reviews (avoids zero-rating schema warnings).
      - html_block: visible <section id="reviews"> ready to inject before
                    </body>. Always rendered (empty-state message if needed).
      - latest_ts:  unix timestamp of the most recent approved review, or 0.
      - count:      number of approved reviews.
      - avg:        average rating rounded to 2 decimals (0.0 if none).
    """
    try:
        items = community_store.feedback().all(include_archived=False)
    except Exception:
        items = []
    items = sorted(items, key=lambda x: x.get("created_at", 0), reverse=True)
    total = len(items)
    heading = _t(lang)["reviews_heading"]

    if total == 0:
        empty = _t(lang)["reviews_none"]
        html_block = (
            f'<section id="reviews" class="seo-block">'
            f'<h2>{_html.escape(heading)}</h2>'
            f'<p>{_html.escape(empty)}</p>'
            f'</section>'
        )
        return {"ld_block": "", "html_block": html_block,
                "latest_ts": 0, "count": 0, "avg": 0.0}

    avg = round(sum(int(it.get("rating", 0)) for it in items) / total, 2)
    latest_ts = max(int(it.get("created_at", 0)) for it in items)
    anon_label = _t(lang)["reviews_anonymous"]

    review_entries: list[dict] = []
    visible_items: list[dict] = []
    for it in items[:_MAX_REVIEWS]:
        r = max(1, min(5, int(it.get("rating", 0))))
        name = (it.get("name") or "").strip() or anon_label
        ts = int(it.get("created_at", 0))
        date_iso = (
            datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
            if ts else ""
        )
        body_text = _localized_comment(it, lang)
        # Review.name satisfies Google's "named element" check: without it,
        # Search Console reports the entity as "Elemento senza nome".
        # itemReviewed is omitted on purpose — this Review is nested under
        # the parent SoftwareApplication's `review[]` property, so the item
        # being reviewed is implicit. Adding itemReviewed here triggers a
        # "directional conflict" warning in Search Console.
        review_name = f"Audiobook Maker — {r}/5 by {name}"
        review_entries.append({
            "@type": "Review",
            "name": review_name,
            "reviewRating": {
                "@type": "Rating", "ratingValue": r,
                "bestRating": 5, "worstRating": 1,
            },
            "author": {"@type": "Person", "name": name},
            "datePublished": date_iso,
            "reviewBody": body_text,
            "inLanguage": (it.get("comment_lang") or lang or "en"),
        })
        visible_items.append({
            "rating": r, "name": name, "date": date_iso, "body": body_text,
        })

    aggregate_doc = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": "Audiobook Maker",
        "url": "https://audiobook-maker.com/",
        "applicationCategory": "MultimediaApplication",
        "operatingSystem": "Web",
        # Nested under SoftwareApplication.aggregateRating — itemReviewed
        # is implicit (the parent IS the item) and adding it explicitly
        # causes a Search Console "directional conflict" warning.
        "aggregateRating": {
            "@type": "AggregateRating",
            "name": "Audiobook Maker User Ratings",
            "ratingValue": avg,
            "bestRating": 5,
            "worstRating": 1,
            "reviewCount": total,
            "ratingCount": total,
        },
        "review": review_entries,
    }
    # Nome e testo dei feedback sono input utente: `seo_ld.ld_json` escapa
    # `<`, `>` e `&`, cosi' nessun valore puo' chiudere lo script (S2).
    ld_block = (
        '<script type="application/ld+json">'
        + _seo_ld.ld_json(aggregate_doc)
        + "</script>"
    )

    avg_label = _t(lang)["reviews_average"]
    based_on = _t(lang)["reviews_based_on"].format(n=total)
    summary_stars = _stars_html(int(round(avg)))

    items_html_parts = []
    for v in visible_items:
        body_esc = _html.escape(v["body"]) if v["body"] else ""
        date_html = (
            f'<time datetime="{v["date"]}" class="review-date">{v["date"]}</time>'
            if v["date"] else ""
        )
        body_html = f'<p class="review-body">{body_esc}</p>' if body_esc else ""
        items_html_parts.append(
            '<li class="review-item">'
            f'<div class="review-head">'
            f'<span class="stars" aria-label="{v["rating"]} / 5">'
            f'{_stars_html(v["rating"])}</span> '
            f'<span class="review-author">{_html.escape(v["name"])}</span>'
            f'{date_html}'
            f'</div>'
            f'{body_html}'
            '</li>'
        )

    items_html = "\n".join(items_html_parts)
    html_block = (
        '<section id="reviews" class="seo-block">'
        f'<h2>{_html.escape(heading)}</h2>'
        '<p class="reviews-summary">'
        f'<span class="stars" aria-hidden="true">{summary_stars}</span> '
        f'<strong>{_html.escape(avg_label)}: {avg} / 5</strong> '
        f'<span class="review-count">— {_html.escape(based_on)}</span>'
        '</p>'
        f'<ul class="reviews-list">{items_html}</ul>'
        '</section>'
    )

    return {
        "ld_block": ld_block,
        "html_block": html_block,
        "latest_ts": latest_ts,
        "count": total,
        "avg": avg,
    }


def llms_txt_block() -> str:
    """Multi-line "User feedback" block for /llms.txt — adds up to three
    recent review excerpts with dates and ratings on top of the headline.

    AI assistants quoting this block get attributable, dated evidence they
    can cite back to a stable URL (the home page reviews section). Returns
    an empty string when there are no approved reviews so the section is
    cleanly omitted from llms.txt.
    """
    try:
        items = community_store.feedback().all(include_archived=False)
    except Exception:
        return ""
    if not items:
        return ""
    items = sorted(items, key=lambda x: x.get("created_at", 0), reverse=True)
    total = len(items)
    avg = round(sum(int(it.get("rating", 0)) for it in items) / total, 2)
    lines = [f"- Aggregate rating: {avg}/5 from {total} verified reviews."]
    # Cap excerpts at 3 — enough to look authentic, short enough that AI
    # citation snippets aren't dominated by review noise.
    for it in items[:3]:
        ts = int(it.get("created_at", 0))
        date_iso = (
            datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
            if ts else "n/a"
        )
        r = max(1, min(5, int(it.get("rating", 0))))
        # Le recensioni arrivano anche in Markdown (titoli "##", grassetti):
        # in un file Markdown i segni spezzerebbero l'elenco.
        comment = " ".join(re.sub(r"[#*`>_]+", " ", it.get("comment") or "").split())
        # Trim very long comments — llms.txt is a summary, not the archive.
        if len(comment) > 200:
            comment = comment[:197].rstrip() + "..."
        if comment:
            lines.append(f'- {date_iso} ({r}/5): "{comment}"')
        else:
            lines.append(f"- {date_iso} ({r}/5): (rating only)")
    return "\n".join(lines)

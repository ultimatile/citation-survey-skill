# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "httpx",
# ]
# ///
"""Survey citing/referenced papers using OpenAlex API.

Usage:
  uv run citation_survey.py citing --doi 10.21468/SciPostPhys.9.4.048
  uv run citation_survey.py citing --arxiv 2004.01015
  uv run citation_survey.py refs --doi 10.21468/SciPostPhys.9.4.048
  uv run citation_survey.py citing --doi 10.21468/SciPostPhys.9.4.048 --filter "kähler,variational principle"
  uv run citation_survey.py citing --doi 10.21468/SciPostPhys.9.4.048 --output results.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

BASE = "https://api.openalex.org"
MAX_ATTEMPTS = 5
# Without a key, OpenAlex returns at most this many works of a list.
KEYLESS_LIMIT = 10_000


def get_json(client: httpx.Client, url: str, params: dict[str, Any]) -> dict[str, Any]:
    """Send a GET request and return the JSON body of the response.

    OpenAlex can stop working on a slow response. The request is repeated after the
    signs of that: HTTP 504, a body that is not valid JSON, and a list that is marked
    by `meta.timed_out` because it lacks works. Raises ValueError if every attempt
    ends this way. Other HTTP errors are raised at once.
    """
    failure = ""
    for attempt in range(MAX_ATTEMPTS):
        if attempt > 0:
            time.sleep(2 ** (attempt - 1))
        response = client.get(url, params=params)
        if response.status_code == 504:
            failure = "HTTP 504"
            continue
        response.raise_for_status()
        try:
            body = response.json()
        except ValueError:
            failure = "a body that is not valid JSON"
            continue
        if body.get("meta", {}).get("timed_out"):
            failure = "a list marked as incomplete"
            continue
        return body
    raise ValueError(
        f"OpenAlex returned no complete response in {MAX_ATTEMPTS} attempts "
        f"(last attempt: {failure}). Try again later."
    )


def resolve_openalex_id(
    client: httpx.Client,
    doi: str | None,
    arxiv_id: str | None,
    api_params: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Resolve a paper to its OpenAlex record."""
    extra = api_params or {}
    if not doi and arxiv_id:
        # The DOI arXiv assigns to the paper. If OpenAlex has merged the preprint
        # with the journal version, it leads to the merged record.
        doi = f"10.48550/arXiv.{arxiv_id}"
    if not doi:
        raise ValueError("Provide --doi or --arxiv")
    return get_json(client, f"{BASE}/works/https://doi.org/{doi}", extra)


def fetch_related_works(
    client: httpx.Client,
    openalex_id: str,
    direction: str,
    per_page: int = 200,
    max_results: int = 2000,
    api_params: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Fetch citing or referenced works.

    Without a key, raises ValueError if the number of works that OpenAlex reports
    differs between pages, if a work is returned twice, or if both that number and
    `max_results` are above KEYLESS_LIMIT.
    """
    api_params = api_params or {}
    results: list[dict[str, Any]] = []
    max_pages = (max_results + per_page - 1) // per_page
    # Without a key, OpenAlex refuses to follow a cursor past the first page.
    # Page numbers need no key, but OpenAlex refuses them past KEYLESS_LIMIT works.
    use_cursor = "api_key" in api_params
    position: dict[str, Any] = {"cursor": "*"} if use_cursor else {"page": 1}
    counts: set[int] = set()

    if direction == "citing":
        filter_key = f"cites:{openalex_id}"
    elif direction == "refs":
        filter_key = f"cited_by:{openalex_id}"
    else:
        raise ValueError(f"Unknown direction: {direction}")

    for page in range(1, max_pages + 1):
        params = {
            "filter": filter_key,
            "per-page": per_page,
            **position,
            **api_params,
        }
        payload = get_json(client, f"{BASE}/works", params)
        batch = payload.get("results", [])
        results.extend(batch)
        meta = payload.get("meta", {})
        if use_cursor:
            next_cursor = meta.get("next_cursor")
            has_more = bool(next_cursor)
            position = {"cursor": next_cursor}
        else:
            # A change to the list can move works across a page boundary, so that
            # they repeat or go missing. A change that alters neither the count nor
            # repeats a work goes unnoticed. A cursor continues from the last work
            # returned, so there a work added or removed elsewhere shifts nothing.
            counts.add(meta["count"])
            if len(counts) > 1 or len({work["id"] for work in results}) < len(results):
                raise ValueError(
                    "The list of works on OpenAlex changed while it was being fetched, "
                    "so works may be missing or repeated. Run the command again."
                )
            if meta["count"] > KEYLESS_LIMIT and max_results > KEYLESS_LIMIT:
                raise ValueError(
                    f"OpenAlex lists {meta['count']:,} matching works, but without an "
                    f"API key it returns only the first {KEYLESS_LIMIT:,}. "
                    f"Set --max-results to {KEYLESS_LIMIT} or less, or give a key: "
                    "a key file with --api-key, or the key itself in OPENALEX_API_KEY."
                )
            has_more = page * per_page < meta["count"]
            position = {"page": page + 1}
        if not has_more or not batch or len(results) >= max_results:
            break
        time.sleep(0.15)

    return results[:max_results]


def abstract_from_inverted_index(inv: dict[str, list[int]] | None) -> str | None:
    if not inv:
        return None
    words = sorted(((pos, tok) for tok, positions in inv.items() for pos in positions))
    return " ".join(tok for _, tok in words)


def to_record(work: dict[str, Any]) -> dict[str, Any]:
    ids = work.get("ids") or {}
    loc = work.get("primary_location") or {}
    source = loc.get("source") or {}
    authors = work.get("authorships") or []
    author_names = [a.get("author", {}).get("display_name", "") for a in authors[:5]]
    return {
        "openalex_id": work.get("id"),
        "doi": ids.get("doi"),
        "title": work.get("title"),
        "year": work.get("publication_year"),
        "authors": author_names,
        "journal": source.get("display_name"),
        "cited_by_count": work.get("cited_by_count"),
        "abstract": abstract_from_inverted_index(work.get("abstract_inverted_index")),
    }


def matches_filter(record: dict[str, Any], keywords: list[str]) -> bool:
    text = f"{record.get('title', '')} {record.get('abstract', '')}".lower()
    return any(kw.lower() in text for kw in keywords)


def print_record(rec: dict[str, Any], verbose: bool = False) -> None:
    authors_str = ", ".join(rec["authors"][:3])
    if len(rec["authors"]) > 3:
        authors_str += " et al."
    print(f"  [{rec['year']}] {rec['title']}")
    print(f"    {authors_str}")
    print(f"    DOI: {rec['doi']}")
    if verbose and isinstance(rec.get("abstract"), str):
        print(f"    Abstract: {rec['abstract'][:300]}...")
    print()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Survey citing/referenced papers via OpenAlex"
    )
    parser.add_argument(
        "direction",
        choices=["citing", "refs"],
        help="citing: papers that cite this work. refs: references of this work",
    )
    parser.add_argument("--doi", help="DOI of the seed paper")
    parser.add_argument(
        "--arxiv", help="Bare arXiv ID of the seed paper, e.g. 2303.06496"
    )
    parser.add_argument(
        "--filter", help="Comma-separated keywords to filter results by title/abstract"
    )
    parser.add_argument(
        "--max-results", type=int, default=2000, help="Maximum number of results"
    )
    parser.add_argument("--output", help="Output file (JSON)")
    parser.add_argument("--verbose", action="store_true", help="Show abstracts")
    parser.add_argument(
        "--api-key",
        help="File that holds only the OpenAlex API key (default: env OPENALEX_API_KEY)",
    )
    return parser


def load_api_key(args: argparse.Namespace) -> str | None:
    if args.api_key:
        try:
            api_key = Path(args.api_key).read_text(encoding="utf-8").strip()
        except OSError as exc:
            # The value is left out of the message because it may be the key itself.
            raise ValueError(
                f"Could not read the file given to --api-key: {exc.strerror}. "
                "The option takes the path of a file that holds only the key, not the key itself."
            ) from exc
        if not api_key:
            raise ValueError("API key file is empty.")
        if len(api_key.split()) > 1:
            raise ValueError(
                "The file given to --api-key must hold only the key, "
                "but whitespace splits its content into several parts."
            )
        return api_key
    return os.environ.get("OPENALEX_API_KEY")


def endpoint_for_error(exc: httpx.HTTPError) -> str:
    request = getattr(exc, "request", None)
    if request is None or getattr(request, "url", None) is None:
        return "api.openalex.org"
    url = request.url
    host = getattr(url, "host", None) or "api.openalex.org"
    path = getattr(url, "path", None) or ""
    return f"{host}{path}"


def rejection_reason(response: httpx.Response) -> str | None:
    """Return the `error` field of a response body, or None if it has no such text.

    The `message` field says more, but it also suggests that an AI agent send the
    user's email address to OpenAlex, and an agent reads the output of this script.
    """
    try:
        body = response.json()
    except ValueError:
        return None
    reason = body.get("error") if isinstance(body, dict) else None
    return reason if reason and isinstance(reason, str) else None


def describe_http_error(exc: httpx.HTTPError) -> str:
    endpoint = endpoint_for_error(exc)
    if isinstance(exc, httpx.TimeoutException):
        return f"Timed out while contacting OpenAlex ({endpoint}). Check your internet connection and try again."
    if isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code
        if status_code in {401, 403}:
            reason = rejection_reason(exc.response)
            detail = f": {reason}" if reason else ""
            return f"OpenAlex rejected the request (HTTP {status_code}){detail}."
        if status_code == 429:
            return "OpenAlex rate-limited the request. Wait and retry, or configure OPENALEX_API_KEY."
        if status_code >= 500:
            return f"OpenAlex is temporarily unavailable ({status_code} from {endpoint}). Try again later."
        return f"OpenAlex returned HTTP {status_code} from {endpoint}."
    return f"Could not reach OpenAlex ({endpoint}). Check your internet connection and try again."


def run(args: argparse.Namespace) -> int:
    if not args.doi and not args.arxiv:
        raise ValueError("Provide --doi or --arxiv")

    api_key = load_api_key(args)
    api_params: dict[str, str] = {}
    if api_key:
        api_params["api_key"] = api_key

    with httpx.Client(timeout=30.0) as client:
        seed = resolve_openalex_id(client, args.doi, args.arxiv, api_params=api_params)
        seed_id = seed["id"]
        print(f"Seed: {seed.get('title')}")
        print(f"  OpenAlex: {seed_id}")
        print(f"  Cited by: {seed.get('cited_by_count')}")
        print()

        works = fetch_related_works(
            client,
            seed_id,
            args.direction,
            max_results=args.max_results,
            api_params=api_params,
        )

    records = [to_record(w) for w in works]

    if args.filter:
        keywords = [kw.strip() for kw in args.filter.split(",")]
        records = [r for r in records if matches_filter(r, keywords)]
        print(f"Filtered to {len(records)} papers matching: {keywords}\n")
    else:
        print(f"Total: {len(records)} papers\n")

    for rec in records:
        print_record(rec, verbose=args.verbose)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=False, indent=2)
        print(f"Saved to {args.output}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except httpx.HTTPError as exc:
        print(f"Error: {describe_http_error(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

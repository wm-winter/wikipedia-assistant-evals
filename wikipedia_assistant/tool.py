"""
The `search_wikipedia` tool: API tool spec + English-Wikipedia integration

Uses the MediaWiki action=query API on en.wikipedia.org. A single API call
combines `generator=search` (relevance ranking) with `prop=extracts` (each
result's plain-text lead intro), so one round-trip gets both the canonical
titles for citation matching and the prose grounding the faithfulness judge
will later verify against.

Failure semantics
- 200 OK with zero search results → return `[]` (frozen contract — the agent
  observes the empty list and decides to reformulate or abstain)
- Transient network error (timeout, connection error, 5xx, 429) → retry once
  with a short backoff
- Persistent failure after retry → re-raise. The eval harness should
  attribute such a trial as tooling-failed rather than mislabel it as a
  legitimate abstention
"""

import time
from typing import TypedDict

import httpx


MAX_RESULTS = 3
# Snippet = the article's full lead section via prop=extracts + exintro=1.
#
# Originally capped at 1200 chars via exchars=1200, but dev-run1 showed every
# unfaithful trial cited a snippet truncated at ~1200 — e.g. the 2018 FIFA
# World Cup lead clipped at "claiming their..." right before "second World Cup
# and becoming the fourth consecutive title won by a European team", so the
# agent (correctly) completed the phrase from priors and the faithfulness
# judge (correctly) flagged the prior-leak.
#
# Investigation revealed that MediaWiki's `exchars` is hard-capped at 1200
# server-side regardless of the requested value, so bumping the param past
# 1200 has no effect. We instead drop `exchars` entirely and take the full
# lead. Sampled lead lengths across diverse articles run ~1500-4000 chars
# (median ~3000); per-call budget at 3 results stays under ~12KB, well
# within Sonnet 4.6's context comfort zone.
WIKIPEDIA_API_URL = 'https://en.wikipedia.org/w/api.php'

# Wikimedia's User-Agent policy requires a descriptive UA with contact info
# https://meta.wikimedia.org/wiki/User-Agent_policy
USER_AGENT = (
    'wikipedia-assistant-evals/0.1 '
    '(https://github.com/wm-winter; warren.winter@gmail.com)'
)

REQUEST_TIMEOUT_SECONDS = 10
RETRY_BACKOFF_SECONDS = 1
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class SearchResult(TypedDict):
    title: str
    snippet: str


SEARCH_WIKIPEDIA_TOOL = {
    'name': 'search_wikipedia',
    'description': (
        'Search English Wikipedia for articles matching the given query. Returns '
        f'up to {MAX_RESULTS} of the most relevant results, ranked by Wikipedia\'s '
        'search relevance. Each result has a `title` (the canonical Wikipedia '
        'article title, with redirects resolved) and a `snippet` (the full text '
        'of the article\'s lead/introduction in plain text). Returns an empty '
        'list when no article matches; in that case, reformulate the query '
        '(canonical entity name, drop modifiers, search a related concept) '
        'before deciding to abstain. The tool may be called multiple times in '
        'one trial, and multiple independent queries may be issued in parallel '
        'within a single turn.'
    ),
    'input_schema': {
        'type': 'object',
        'properties': {
            'query': {
                'type': 'string',
                'description': (
                    'A search query for Wikipedia. Use natural-language terms; '
                    'the search is not restricted to article titles.'
                ),
            },
        },
        'required': ['query'],
    },
}


def _is_retryable_http_error(exc: httpx.HTTPStatusError) -> bool:
    """5xx and 429 are worth retrying once; other 4xx are client errors and not"""
    return exc.response.status_code in RETRYABLE_STATUS_CODES


def _get_with_retry(params: dict) -> httpx.Response:
    """
    GET the MediaWiki API, retrying once on transient failures

    Transient = ConnectError, TimeoutException, or HTTPStatusError with a
    retryable status code (5xx or 429). Other HTTPStatusError variants are
    re-raised immediately. The second consecutive transient failure is
    re-raised.

    Args:
        params (dict): query-string parameters forwarded to MediaWiki

    Returns:
        The successful `httpx.Response`

    Raises:
        httpx.HTTPError: on persistent failure (one retry already attempted)
            or on a non-retryable HTTP status
    """
    headers = {'User-Agent': USER_AGENT}
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            response = httpx.get(
                WIKIPEDIA_API_URL,
                params=params,
                headers=headers,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as exc:
            if not _is_retryable_http_error(exc):
                raise
            last_exc = exc
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            last_exc = exc
        if attempt == 0:
            time.sleep(RETRY_BACKOFF_SECONDS)
    assert last_exc is not None  # unreachable: the loop always sets last_exc before exit
    raise last_exc


def search_wikipedia(query: str) -> list[SearchResult]:
    """
    Search English Wikipedia and return up to `MAX_RESULTS` articles with their
    lead extracts

    One MediaWiki action=query call combines `generator=search` (relevance
    ranking) with `prop=extracts` (`exintro=1`, `explaintext=1`, `redirects=1`).
    Results are ordered by Wikipedia's search rank.

    Args:
        query (str): The user's search query, passed verbatim from the model's
            tool call

    Returns:
        A list of `{title, snippet}` dicts (up to `MAX_RESULTS`), ordered by
        Wikipedia search relevance. Empty list signals no match — the agent is
        expected to reformulate or abstain rather than guess

    Raises:
        httpx.HTTPError: on persistent network failure (one retry already
            attempted)
    """
    params = {
        'action': 'query',
        'format': 'json',
        'formatversion': '2',
        'generator': 'search',
        'gsrsearch': query,
        'gsrlimit': str(MAX_RESULTS),
        'prop': 'extracts',
        'exintro': '1',
        'explaintext': '1',
        'exlimit': 'max',
        # Note: deliberately omitting `exchars` — see header comment. The
        # MediaWiki cap is 1200 server-side regardless of requested value;
        # the full intro (exintro=1 alone) is the only way past it.
        'redirects': '1',
    }

    response = _get_with_retry(params)
    data = response.json()

    # On a zero-result search, MediaWiki omits the `query` key entirely
    pages = data.get('query', {}).get('pages', [])
    if not pages:
        return []

    # generator=search tags each page with an `index` giving its search rank;
    # sort by it so result[0] is the top-ranked article
    pages_sorted = sorted(pages, key=lambda p: p.get('index', 0))

    return [
        {
            'title': page['title'],
            'snippet': page.get('extract', ''),
        }
        for page in pages_sorted
    ]

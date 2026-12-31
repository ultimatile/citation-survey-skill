from __future__ import annotations

import argparse
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Self
from unittest import mock
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "citation_survey.py"


class FakeUrl:
    def __init__(self, host: str = "api.openalex.org", path: str = "/works") -> None:
        self.host = host
        self.path = path


class FakeRequest:
    def __init__(self, host: str = "api.openalex.org", path: str = "/works") -> None:
        self.url = FakeUrl(host=host, path=path)


class FakeHTTPError(Exception):
    def __init__(self, message: str = "", request: FakeRequest | None = None) -> None:
        super().__init__(message)
        self.request = request


class FakeRequestError(FakeHTTPError):
    pass


class FakeTimeoutException(FakeRequestError):
    pass


class FakeResponse:
    def __init__(
        self,
        status_code: int,
        payload: dict[str, Any] | None = None,
        url: str = "https://api.openalex.org/works",
        body: bytes | None = None,
    ) -> None:
        self.status_code = status_code
        self.body = json.dumps(payload or {}).encode() if body is None else body
        self.url = url

    def json(self) -> Any:  # Any: a body can hold any JSON value.
        return json.loads(self.body)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = FakeRequest(path=urlsplit(self.url).path)
            raise FakeHTTPStatusError(
                str(self.status_code), request=request, response=self
            )


class FakeHTTPStatusError(FakeRequestError):
    def __init__(
        self,
        message: str = "",
        request: FakeRequest | None = None,
        response: FakeResponse | None = None,
    ) -> None:
        super().__init__(message, request=request)
        self.response = response or FakeResponse(500)


class FakeClient:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class RecordingClient(FakeClient):
    """Answers every GET with the same status and payload, and records the requests."""

    def __init__(
        self, status_code: int = 200, payload: dict[str, Any] | None = None
    ) -> None:
        super().__init__()
        self.status_code = status_code
        self.payload = payload
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, params: dict[str, str]) -> FakeResponse:
        self.calls.append((url, dict(params)))
        return FakeResponse(self.status_code, payload=self.payload, url=url)


class FakeOpenAlex(FakeClient):
    """Pages through a list of works, and records the list requests.

    Like OpenAlex, it refuses a second cursor page without a key, and page numbers
    past 10,000 works. Its cursor is an offset, unlike OpenAlex's.

    Any other request gets the seed work. After the first page, the list becomes
    `later_ids` if that is given.
    """

    def __init__(self, ids: list[str], later_ids: list[str] | None = None) -> None:
        super().__init__()
        self.ids = ids
        self.later_ids = later_ids
        self.requests: list[dict[str, Any]] = []

    def get(self, url: str, params: dict[str, Any]) -> FakeResponse:
        if not url.endswith("/works"):
            return FakeResponse(200, {"id": SEED_ID, "title": "Seed"}, url=url)
        self.requests.append(dict(params))
        size = params["per-page"]
        by_cursor = "cursor" in params
        if by_cursor:
            cursor = params["cursor"]
            start = 0 if cursor == "*" else int(cursor.removeprefix("after-"))
            if start > 0 and "api_key" not in params:
                return FakeResponse(
                    401, {"error": "API key required for cursor paging"}, url=url
                )
        else:
            start = (params["page"] - 1) * size
            if start + size > 10_000:
                return FakeResponse(400, {"error": "Pagination error."}, url=url)
        batch = self.ids[start : start + size]
        meta: dict[str, Any] = {"count": len(self.ids)}
        if by_cursor:
            meta["next_cursor"] = f"after-{start + size}" if batch else None
        if self.later_ids is not None:
            self.ids = self.later_ids
        works = [{"id": work_id, "title": work_id} for work_id in batch]
        return FakeResponse(200, {"meta": meta, "results": works}, url=url)


class CannedClient(FakeClient):
    """Answers the GETs with the given responses, in order, and records the requests."""

    def __init__(self, *responses: FakeResponse) -> None:
        super().__init__()
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str, params: dict[str, Any]) -> FakeResponse:
        self.calls.append((url, dict(params)))
        return self.responses.pop(0)


class InterruptedOpenAlex(FakeOpenAlex):
    """A FakeOpenAlex that fails after the first list request.

    It answers the next `times` list requests with the given response.
    """

    def __init__(self, ids: list[str], response: FakeResponse, times: int) -> None:
        super().__init__(ids)
        self.response = response
        self.times = times

    def get(self, url: str, params: dict[str, Any]) -> FakeResponse:
        response = super().get(url, params)
        if url.endswith("/works") and 2 <= len(self.requests) <= 1 + self.times:
            return self.response
        return response


def load_module():
    fake_httpx = types.ModuleType("httpx")
    fake_httpx.Client = FakeClient
    fake_httpx.HTTPError = FakeHTTPError
    fake_httpx.RequestError = FakeRequestError
    fake_httpx.TimeoutException = FakeTimeoutException
    fake_httpx.HTTPStatusError = FakeHTTPStatusError

    previous_httpx = sys.modules.get("httpx")
    sys.modules["httpx"] = fake_httpx

    try:
        spec = importlib.util.spec_from_file_location(
            "citation_survey_under_test", SCRIPT_PATH
        )
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        if previous_httpx is None:
            del sys.modules["httpx"]
        else:
            sys.modules["httpx"] = previous_httpx


MODULE = load_module()

ARXIV_DOI_URL = "https://api.openalex.org/works/https://doi.org/10.48550/arXiv."
SEED_ID = "https://openalex.org/W0"


def work_ids(count: int) -> list[str]:
    return [f"https://openalex.org/W{number}" for number in range(1, count + 1)]


# The complete responses to the two requests of a survey that finds one work.
SEED = FakeResponse(200, {"id": SEED_ID, "title": "Seed"})
PAGE = FakeResponse(200, {"meta": {"count": 1}, "results": [{"id": work_ids(1)[0]}]})

SEED_CALL = ("https://api.openalex.org/works/https://doi.org/10.1/example", {})
LIST_CALL = (
    "https://api.openalex.org/works",
    {"filter": f"cites:{SEED_ID}", "per-page": 200, "page": 1},
)

HTTP_504 = FakeResponse(504)
CUT_OFF = FakeResponse(200, body=b'{"results": [')
CUT_OFF_IN_CHARACTER = FakeResponse(200, body=b'{"title": "\xe3\x81')
INCOMPLETE_LIST = FakeResponse(
    200,
    {
        "meta": {"count": 1, "next_cursor": "after-1", "timed_out": True},
        "results": [{"id": "https://openalex.org/W999"}],
    },
)

# (request that gets the response, response, how the error message names it)
UNFINISHED = [
    ("seed", HTTP_504, "HTTP 504"),
    ("seed", CUT_OFF, "a body that is not valid JSON"),
    ("seed", CUT_OFF_IN_CHARACTER, "a body that is not valid JSON"),
    ("list", HTTP_504, "HTTP 504"),
    ("list", CUT_OFF, "a body that is not valid JSON"),
    ("list", CUT_OFF_IN_CHARACTER, "a body that is not valid JSON"),
    ("list", INCOMPLETE_LIST, "a list marked as incomplete"),
]


def fetch(client: FakeClient, direction: str = "citing", **options: Any) -> list[str]:
    """Return the IDs that fetch_related_works finds, without its pauses."""
    with mock.patch.object(MODULE.time, "sleep"):
        works = MODULE.fetch_related_works(client, SEED_ID, direction, **options)
    return [work["id"] for work in works]


def run_main(argv: list[str]) -> tuple[int, str]:
    """Run the CLI entry point and return its exit code and stderr."""
    stderr = io.StringIO()
    with redirect_stderr(stderr):
        exit_code = MODULE.main(argv)
    return exit_code, stderr.getvalue()


def run_survey(
    client: FakeClient,
    argv: tuple[str, ...] = ("citing", "--doi", "10.1/example"),
    api_key: str = "",
    pauses: list[float] | None = None,
) -> tuple[int, str, str]:
    """Run the CLI on a fake client and return its exit code, stdout and stderr.

    `api_key` becomes OPENALEX_API_KEY. An empty one means that no key is given.
    The script does not pause. The pauses it asks for are added to `pauses`.
    """
    stdout = io.StringIO()
    asked = [] if pauses is None else pauses
    with (
        mock.patch.object(MODULE.httpx, "Client", return_value=client),
        mock.patch.dict(os.environ, {"OPENALEX_API_KEY": api_key}),
        mock.patch.object(MODULE.time, "sleep", side_effect=asked.append),
        redirect_stdout(stdout),
    ):
        exit_code, stderr = run_main(list(argv))
    return exit_code, stdout.getvalue(), stderr


def survey_argv(max_results: int, direction: str = "citing") -> tuple[str, ...]:
    return (direction, "--doi", "10.1/example", "--max-results", str(max_results))


def read_section(document: str, heading: str) -> str:
    """Return the text under a level-2 heading of a document in the repository root.

    Raises ValueError if the heading is missing or nothing follows it.
    """
    text = (ROOT / document).read_text(encoding="utf-8")
    match = re.search(
        rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL
    )
    section = match.group(1).strip() if match else ""
    if not section:
        raise ValueError(f"{document} has no text under '## {heading}'")
    return section


def parser_argument_names() -> set[str]:
    """Return the names of the script's arguments, leaving out --help."""
    names: set[str] = set()
    for action in MODULE.build_parser()._actions:
        names.update(action.option_strings or [action.dest])
    return names - {"-h", "--help"}


class CitationSurveyTests(unittest.TestCase):
    def test_load_api_key_from_file(self) -> None:
        with tempfile.NamedTemporaryFile("w+", encoding="utf-8") as tmp:
            tmp.write("  secret-key  \n")
            tmp.flush()
            args = argparse.Namespace(api_key=tmp.name)
            self.assertEqual(MODULE.load_api_key(args), "secret-key")

    def test_load_api_key_rejects_empty_or_whitespace_split_content(self) -> None:
        cases = {
            "   \n": "empty",
            "KEY=DUMMY-1\nOTHER=DUMMY-2\n": "only the key",
            "DUMMY-1\tDUMMY-2": "only the key",
        }
        for content, reason in cases.items():
            with (
                self.subTest(content=content),
                tempfile.NamedTemporaryFile("w+", encoding="utf-8") as tmp,
            ):
                tmp.write(content)
                tmp.flush()
                args = argparse.Namespace(api_key=tmp.name)
                with self.assertRaisesRegex(ValueError, reason) as raised:
                    MODULE.load_api_key(args)
                self.assertNotIn("DUMMY", str(raised.exception))

    def test_main_does_not_print_unreadable_api_key_value(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cases = {
                "missing file": str(Path(directory) / "DUMMY-KEY-123"),
                "directory": directory,
            }
            for case, value in cases.items():
                with self.subTest(case=case):
                    with self.assertRaises(OSError) as unreadable:
                        Path(value).read_text(encoding="utf-8")
                    exit_code, stderr = run_main(
                        ["citing", "--doi", "10.1/example", "--api-key", value]
                    )
                    self.assertEqual(exit_code, 1)
                    self.assertIn("--api-key", stderr)
                    self.assertIn(str(unreadable.exception.strerror), stderr)
                    self.assertNotIn(Path(value).name, stderr)

    def test_documented_options_match_parser(self) -> None:
        for document in ("SKILL.md", "README.md"):
            with self.subTest(document=document):
                options = read_section(document, "Options")
                documented = set(re.findall(r"^- `([^`]+)`", options, re.MULTILINE))
                self.assertEqual(documented, parser_argument_names())

    def test_documents_mention_only_existing_options(self) -> None:
        for document in ("SKILL.md", "README.md"):
            with self.subTest(document=document):
                text = (ROOT / document).read_text(encoding="utf-8")
                mentioned = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", text))
                self.assertIn("--doi", mentioned)
                self.assertEqual(mentioned - parser_argument_names(), set())

    def test_skill_and_readme_describe_options_alike(self) -> None:
        for heading in ("Options", "API Key"):
            with self.subTest(heading=heading):
                self.assertEqual(
                    read_section("SKILL.md", heading),
                    read_section("README.md", heading),
                )

    def test_main_reports_network_errors_without_traceback(self) -> None:
        request_error = FakeRequestError("offline", request=FakeRequest())
        with mock.patch.object(
            MODULE, "resolve_openalex_id", side_effect=request_error
        ):
            exit_code, stderr = run_main(["citing", "--doi", "10.1/example"])
        self.assertEqual(exit_code, 1)
        self.assertIn("Could not reach OpenAlex", stderr)
        self.assertNotIn("Traceback", stderr)

    def test_main_reports_rate_limit_errors(self) -> None:
        rate_limit_error = FakeHTTPStatusError(
            "rate limited",
            request=FakeRequest(),
            response=FakeResponse(429),
        )
        with mock.patch.object(
            MODULE, "resolve_openalex_id", side_effect=rate_limit_error
        ):
            exit_code, stderr = run_main(["citing", "--doi", "10.1/example"])
        self.assertEqual(exit_code, 1)
        self.assertIn("rate-limited", stderr)

    def test_resolve_arxiv_id_requests_only_the_arxiv_doi(self) -> None:
        work = {"id": "https://openalex.org/W1", "title": "Seed"}
        for arxiv_id in ("2303.06496", "hep-th/9711200"):
            with self.subTest(arxiv_id=arxiv_id):
                client = RecordingClient(payload=work)
                record = MODULE.resolve_openalex_id(
                    client, None, arxiv_id, api_params={"api_key": "secret"}
                )
                self.assertEqual(record, work)
                self.assertEqual(
                    client.calls, [(ARXIV_DOI_URL + arxiv_id, {"api_key": "secret"})]
                )

    def test_resolve_unknown_arxiv_id_raises_without_another_request(self) -> None:
        client = RecordingClient(status_code=404)
        with self.assertRaises(FakeHTTPStatusError):
            MODULE.resolve_openalex_id(client, None, "2303.99999")
        self.assertEqual(client.calls, [(ARXIV_DOI_URL + "2303.99999", {})])

    def test_resolve_prefers_doi_over_arxiv_id(self) -> None:
        client = RecordingClient(payload={"id": "https://openalex.org/W1"})
        MODULE.resolve_openalex_id(client, "10.1/example", "2303.06496")
        self.assertEqual(
            client.calls,
            [("https://api.openalex.org/works/https://doi.org/10.1/example", {})],
        )

    def test_resolve_without_identifier_sends_no_request(self) -> None:
        client = RecordingClient()
        with self.assertRaises(ValueError):
            MODULE.resolve_openalex_id(client, None, None)
        self.assertEqual(client.calls, [])

    def test_main_names_the_unknown_arxiv_id(self) -> None:
        client = RecordingClient(status_code=404)
        exit_code, _, stderr = run_survey(client, ("citing", "--arxiv", "2303.99999"))
        self.assertEqual(exit_code, 1)
        self.assertIn("404", stderr)
        self.assertIn("10.48550/arXiv.2303.99999", stderr)

    def test_fetch_without_key_requests_page_numbers(self) -> None:
        cases = [
            # (matching works, max_results, requested pages, fetched works)
            (0, 2000, [1], 0),
            (284, 2000, [1, 2], 284),
            (400, 2000, [1, 2], 400),
            (450, 2000, [1, 2, 3], 450),
            (450, 250, [1, 2], 250),
            (450, 200, [1], 200),
            (450, 0, [], 0),
        ]
        for matching, max_results, pages, fetched in cases:
            with self.subTest(matching=matching, max_results=max_results):
                client = FakeOpenAlex(work_ids(matching))
                self.assertEqual(
                    fetch(client, max_results=max_results), work_ids(fetched)
                )
                self.assertEqual(
                    client.requests,
                    [
                        {"filter": f"cites:{SEED_ID}", "per-page": 200, "page": page}
                        for page in pages
                    ],
                )

    def test_fetch_references_without_key_past_the_first_page(self) -> None:
        client = FakeOpenAlex(work_ids(284))
        self.assertEqual(fetch(client, "refs"), work_ids(284))
        self.assertEqual(
            [request["filter"] for request in client.requests],
            [f"cited_by:{SEED_ID}"] * 2,
        )

    def test_fetch_without_key_stops_at_an_empty_page(self) -> None:
        client = RecordingClient(payload={"meta": {"count": 450}, "results": []})
        self.assertEqual(fetch(client), [])
        self.assertEqual(len(client.calls), 1)

    def test_fetch_with_key_follows_the_cursor(self) -> None:
        client = FakeOpenAlex(work_ids(450))
        self.assertEqual(fetch(client, api_params={"api_key": "secret"}), work_ids(450))
        self.assertEqual(
            client.requests,
            [
                {
                    "filter": f"cites:{SEED_ID}",
                    "per-page": 200,
                    "cursor": cursor,
                    "api_key": "secret",
                }
                for cursor in ("*", "after-200", "after-400", "after-600")
            ],
        )

    def test_fetch_with_key_stops_without_a_next_cursor(self) -> None:
        payload = {
            "meta": {"count": 2, "next_cursor": None},
            "results": [{"id": work_id} for work_id in work_ids(2)],
        }
        client = RecordingClient(payload=payload)
        self.assertEqual(fetch(client, api_params={"api_key": "secret"}), work_ids(2))
        self.assertEqual(len(client.calls), 1)

    def test_fetch_with_key_accepts_a_list_that_changes_between_pages(self) -> None:
        ids = work_ids(400)
        client = FakeOpenAlex(ids, later_ids=[*ids, "https://openalex.org/W999"])
        self.assertEqual(
            fetch(client, api_params={"api_key": "secret"}),
            [*ids, "https://openalex.org/W999"],
        )

    def test_main_with_key_sends_it_with_every_list_request(self) -> None:
        client = FakeOpenAlex(work_ids(284))
        exit_code, stdout, _ = run_survey(client, api_key="secret")
        self.assertEqual(exit_code, 0)
        self.assertIn("Total: 284 papers", stdout)
        self.assertEqual(
            [(request["cursor"], request["api_key"]) for request in client.requests],
            [("*", "secret"), ("after-200", "secret"), ("after-400", "secret")],
        )

    def test_main_without_key_prints_every_work_past_the_first_page(self) -> None:
        exit_code, stdout, stderr = run_survey(FakeOpenAlex(work_ids(284)))
        self.assertEqual((exit_code, stderr), (0, ""))
        self.assertIn("Total: 284 papers", stdout)
        titles = re.findall(r"^  \[None\] (.*)$", stdout, re.MULTILINE)
        self.assertEqual(titles, work_ids(284))

    def test_main_without_key_fails_only_past_10000_works(self) -> None:
        cases = [
            # (matching works, --max-results, exit code, printed text)
            (10_001, 10_000, 0, "Total: 10000 papers"),
            (10_000, 10_001, 0, "Total: 10000 papers"),
            (10_001, 10_001, 1, "returns only the first 10,000"),
        ]
        for matching, max_results, expected_exit_code, text in cases:
            with self.subTest(matching=matching, max_results=max_results):
                exit_code, stdout, stderr = run_survey(
                    FakeOpenAlex(work_ids(matching)), survey_argv(max_results)
                )
                self.assertEqual(exit_code, expected_exit_code)
                self.assertIn(text, stdout if expected_exit_code == 0 else stderr)

    def test_main_without_key_names_the_limit_after_one_list_request(self) -> None:
        cases = [
            # (direction, matching works, --max-results, printed number of works)
            ("citing", 10_001, 10_001, "10,001"),
            ("refs", 10_001, 10_001, "10,001"),
            ("citing", 10_002, 20_000, "10,002"),
        ]
        for direction, matching, max_results, printed in cases:
            with self.subTest(direction=direction, matching=matching):
                client = FakeOpenAlex(work_ids(matching))
                exit_code, stdout, stderr = run_survey(
                    client, survey_argv(max_results, direction)
                )
                self.assertEqual(exit_code, 1)
                self.assertEqual(
                    stderr,
                    f"Error: OpenAlex lists {printed} matching works, but without an "
                    "API key it returns only the first 10,000. Set --max-results to "
                    "10000 or less, or give a key: a key file with --api-key, or the "
                    "key itself in OPENALEX_API_KEY.\n",
                )
                self.assertEqual(len(client.requests), 1)
                self.assertNotIn("Total:", stdout)
                self.assertNotIn(work_ids(1)[0], stdout)

    def test_main_without_key_names_the_limit_if_the_first_page_is_empty(self) -> None:
        empty_page = FakeResponse(200, {"meta": {"count": 10_001}, "results": []})
        exit_code, stdout, stderr = run_survey(
            CannedClient(SEED, empty_page), survey_argv(10_001)
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("returns only the first 10,000", stderr)
        self.assertNotIn("Total:", stdout)

    def test_main_with_key_prints_more_than_10000_works(self) -> None:
        exit_code, stdout, stderr = run_survey(
            FakeOpenAlex(work_ids(10_001)), survey_argv(10_001), api_key="secret"
        )
        self.assertEqual((exit_code, stderr), (0, ""))
        self.assertIn("Total: 10001 papers", stdout)

    def test_main_without_key_reports_a_list_that_grows_past_10000_works(self) -> None:
        client = FakeOpenAlex(work_ids(10_000), later_ids=work_ids(10_001))
        exit_code, _, stderr = run_survey(client, survey_argv(10_001))
        self.assertEqual(exit_code, 1)
        self.assertIn("changed while it was being fetched", stderr)

    def test_main_reports_a_list_that_changes_between_pages(self) -> None:
        ids = work_ids(400)
        cases = {
            "a work repeats and the count stays": ["https://openalex.org/W999"]
            + ids[:-1],
            "the count changes and no work repeats": ids[1:],
        }
        for case, later_ids in cases.items():
            with self.subTest(case=case):
                exit_code, _, stderr = run_survey(FakeOpenAlex(ids, later_ids))
                self.assertEqual(exit_code, 1)
                self.assertIn("changed while it was being fetched", stderr)

    def test_main_prints_the_error_field_of_a_rejection(self) -> None:
        cases = {401: "Invalid or missing API key", 403: "Plan upgrade required"}
        for status_code, reason in cases.items():
            with self.subTest(status_code=status_code):
                payload = {"error": reason, "message": "Send an email."}
                client = CannedClient(FakeResponse(status_code, payload))
                exit_code, _, stderr = run_survey(client)
                self.assertEqual(exit_code, 1)
                self.assertEqual(
                    stderr,
                    f"Error: OpenAlex rejected the request (HTTP {status_code}): "
                    f"{reason}.\n",
                )

    def test_main_reports_a_rejection_without_a_readable_reason(self) -> None:
        bodies = (
            b"<html>Forbidden</html>",
            b"",
            b"\xff",
            b"[]",
            b"null",
            b'{"message": "Send an email."}',
            b'{"error": null}',
            b'{"error": ""}',
            b'{"error": {"message": "Send an email."}}',
        )
        for body in bodies:
            with self.subTest(body=body):
                client = CannedClient(FakeResponse(403, body=body))
                exit_code, _, stderr = run_survey(client)
                self.assertEqual(exit_code, 1)
                self.assertEqual(
                    stderr, "Error: OpenAlex rejected the request (HTTP 403).\n"
                )

    def run_survey_with(
        self,
        request: str,
        responses: list[FakeResponse],
        calls: list[tuple[str, dict[str, Any]]],
        pauses: list[float],
    ) -> tuple[int, str, str]:
        """Run a survey whose seed or list request first gets the given responses.

        Any request after them gets a complete response. Checks which requests the
        survey sends and which pauses it makes, and returns what run_survey returns.
        """
        if request == "seed":
            client = CannedClient(*responses, SEED, PAGE)
        else:
            client = CannedClient(SEED, *responses, PAGE)
        made: list[float] = []
        result = run_survey(client, pauses=made)
        self.assertEqual(client.calls, calls)
        self.assertEqual(made, pauses)
        return result

    def test_main_recovers_from_four_unfinished_responses(self) -> None:
        calls = {
            "seed": [SEED_CALL] * 5 + [LIST_CALL],
            "list": [SEED_CALL] + [LIST_CALL] * 5,
        }
        for request, response, _ in UNFINISHED:
            with self.subTest(request=request, body=response.body):
                exit_code, stdout, stderr = self.run_survey_with(
                    request, [response] * 4, calls[request], [1, 2, 4, 8]
                )
                self.assertEqual((exit_code, stderr), (0, ""))
                self.assertIn("Total: 1 papers", stdout)

    def test_main_gives_up_after_five_unfinished_responses(self) -> None:
        calls = {"seed": [SEED_CALL] * 5, "list": [SEED_CALL] + [LIST_CALL] * 5}
        for request, response, reason in UNFINISHED:
            with self.subTest(request=request, body=response.body):
                exit_code, _, stderr = self.run_survey_with(
                    request, [response] * 5, calls[request], [1, 2, 4, 8]
                )
                self.assertEqual(exit_code, 1)
                self.assertEqual(
                    stderr,
                    "Error: OpenAlex returned no complete response in 5 attempts "
                    f"(last attempt: {reason}). Try again later.\n",
                )

    def test_main_names_the_last_unfinished_response(self) -> None:
        cases = [
            ([CUT_OFF] * 4 + [HTTP_504], "HTTP 504"),
            ([INCOMPLETE_LIST] * 4 + [CUT_OFF], "a body that is not valid JSON"),
            ([HTTP_504] * 4 + [INCOMPLETE_LIST], "a list marked as incomplete"),
        ]
        for responses, reason in cases:
            with self.subTest(reason=reason):
                _, _, stderr = run_survey(CannedClient(SEED, *responses))
                self.assertIn(f"(last attempt: {reason})", stderr)

    def test_main_sends_a_request_once_after_another_http_error(self) -> None:
        calls = {"seed": [SEED_CALL], "list": [SEED_CALL, LIST_CALL]}
        for status_code in (400, 401, 403, 404, 429, 500, 502, 503):
            for request in ("seed", "list"):
                with self.subTest(status_code=status_code, request=request):
                    exit_code, _, _ = self.run_survey_with(
                        request, [FakeResponse(status_code)], calls[request], []
                    )
                    self.assertEqual(exit_code, 1)

    def test_fetch_accepts_a_list_that_is_marked_as_complete(self) -> None:
        payload = {
            "meta": {"count": 1, "timed_out": False},
            "results": [{"id": work_ids(1)[0]}],
        }
        client = RecordingClient(payload=payload)
        self.assertEqual(fetch(client), work_ids(1))
        self.assertEqual(len(client.calls), 1)

    def test_fetch_continues_after_an_unfinished_second_page(self) -> None:
        for api_params in ({}, {"api_key": "secret"}):
            for response in (HTTP_504, CUT_OFF, INCOMPLETE_LIST):
                with self.subTest(api_params=api_params, body=response.body):
                    smooth = FakeOpenAlex(work_ids(450))
                    fetch(smooth, api_params=api_params)
                    client = InterruptedOpenAlex(work_ids(450), response, times=1)
                    self.assertEqual(
                        fetch(client, api_params=api_params), work_ids(450)
                    )
                    first, second, *rest = smooth.requests
                    self.assertEqual(client.requests, [first, second, second, *rest])

    def test_main_prints_no_works_if_a_later_page_stays_unfinished(self) -> None:
        for api_key in ("", "secret"):
            for response in (HTTP_504, CUT_OFF, INCOMPLETE_LIST):
                with self.subTest(api_key=api_key, body=response.body):
                    client = InterruptedOpenAlex(work_ids(450), response, times=5)
                    exit_code, stdout, stderr = run_survey(client, api_key=api_key)
                    self.assertEqual(exit_code, 1)
                    self.assertIn("no complete response in 5 attempts", stderr)
                    self.assertNotIn("Total:", stdout)
                    self.assertNotIn(work_ids(1)[0], stdout)

    def test_main_does_not_repeat_a_request_that_times_out(self) -> None:
        timeout = FakeTimeoutException("slow", request=FakeRequest())
        client = FakeClient()
        client.get = mock.Mock(side_effect=timeout)
        exit_code, _, stderr = run_survey(client)
        self.assertEqual(exit_code, 1)
        self.assertIn("Timed out", stderr)
        client.get.assert_called_once()


if __name__ == "__main__":
    unittest.main()

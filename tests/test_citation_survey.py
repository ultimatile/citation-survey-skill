from __future__ import annotations

import argparse
import importlib.util
import io
import os
import re
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr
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
    ) -> None:
        self.status_code = status_code
        self.payload = payload or {}
        self.url = url

    def json(self) -> dict[str, Any]:
        return self.payload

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


def run_main(argv: list[str]) -> tuple[int, str]:
    """Run the CLI entry point and return its exit code and stderr."""
    stderr = io.StringIO()
    with redirect_stderr(stderr):
        exit_code = MODULE.main(argv)
    return exit_code, stderr.getvalue()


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
        with (
            mock.patch.object(MODULE.httpx, "Client", return_value=client),
            mock.patch.dict(os.environ, {"OPENALEX_API_KEY": ""}),
        ):
            exit_code, stderr = run_main(["citing", "--arxiv", "2303.99999"])
        self.assertEqual(exit_code, 1)
        self.assertIn("404", stderr)
        self.assertIn("10.48550/arXiv.2303.99999", stderr)


if __name__ == "__main__":
    unittest.main()

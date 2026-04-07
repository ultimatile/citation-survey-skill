from __future__ import annotations

import argparse
import importlib.util
import io
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock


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
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class FakeHTTPStatusError(FakeRequestError):
    def __init__(self, message: str = "", request: FakeRequest | None = None, response: FakeResponse | None = None) -> None:
        super().__init__(message, request=request)
        self.response = response or FakeResponse(500)


class FakeClient:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self) -> "FakeClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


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
        spec = importlib.util.spec_from_file_location("citation_survey_under_test", SCRIPT_PATH)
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


class CitationSurveyTests(unittest.TestCase):
    def test_load_api_key_from_file(self) -> None:
        with tempfile.NamedTemporaryFile("w+", encoding="utf-8") as tmp:
            tmp.write("  secret-key  \n")
            tmp.flush()
            args = argparse.Namespace(api_key=None, api_key_file=tmp.name)
            self.assertEqual(MODULE.load_api_key(args), "secret-key")

    def test_load_api_key_warns_for_command_line_secret(self) -> None:
        args = argparse.Namespace(api_key="secret-key", api_key_file=None)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            api_key = MODULE.load_api_key(args)
        self.assertEqual(api_key, "secret-key")
        self.assertIn("shell history", stderr.getvalue())

    def test_main_reports_network_errors_without_traceback(self) -> None:
        stderr = io.StringIO()
        request_error = FakeRequestError("offline", request=FakeRequest())
        with mock.patch.object(MODULE, "resolve_openalex_id", side_effect=request_error):
            with redirect_stderr(stderr):
                exit_code = MODULE.main(["citing", "--doi", "10.1/example"])
        self.assertEqual(exit_code, 1)
        self.assertIn("Could not reach OpenAlex", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_main_reports_rate_limit_errors(self) -> None:
        stderr = io.StringIO()
        rate_limit_error = FakeHTTPStatusError(
            "rate limited",
            request=FakeRequest(),
            response=FakeResponse(429),
        )
        with mock.patch.object(MODULE, "resolve_openalex_id", side_effect=rate_limit_error):
            with redirect_stderr(stderr):
                exit_code = MODULE.main(["citing", "--doi", "10.1/example"])
        self.assertEqual(exit_code, 1)
        self.assertIn("rate-limited", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()

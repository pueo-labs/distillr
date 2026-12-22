"""Regression tests for Wave 1 security, trust-boundary, and cost-policy audit fixes."""

from __future__ import annotations

import ipaddress
import json
import urllib.request
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from typer.testing import CliRunner

from distill.commands import _command_cost as command_cost_mod
from distill.commands import _learning as learning_mod
from distill.commands import bench as bench_mod
from distill.commands import topic_watch as topic_watch_mod
from distill.config import DistillConfig
from distill.eval import harness as harness_mod
from distill.eval.fixtures import load_fixtures
from distill.ingestors import net as net_mod
from distill.ingestors.papers import arxiv as arxiv_mod
from distill.ingestors.sites import system_browser as browser_mod
from distill.ingestors.youtube import browser_search as yt_browser_mod
from distill.library import TopicWatchEntry
from distill.library.confined_state import (
    _confined_write_lock,
    atomic_write_confined_text,
    confined_state_lock_path,
)
from distill.library.okf import OkfIssue, OkfValidationResult
from distill.llm.cost_policy import CostPolicyError
from distill.mcp import server as mcp_server
from distill.mcp.tools import okf as mcp_okf
from distill.mcp.tools import watch as mcp_watch
from distill.pipeline.costs import BudgetExceededError, CostTracker, ProjectedBudgetExceededError
from distill.web import theme as theme_mod
from distill.web.server import create_app as create_web_app
from tests.unit.mcp._result_view import unwrap_result


class TestNetSecurityFixes:
    @pytest.mark.parametrize(
        "addr",
        [
            "::127.0.0.1",
            "::169.254.169.254",
            "::10.0.0.1",
            "::8.8.8.8",
            "2001:0:7f00:1::1",
            "2001:0:4136:e378:8000:63bf:3fff:fdd2",
            "2002:0808:0808::1",
            "2002:7f00:1::1",
            "::ffff:127.0.0.1",
            "64:ff9b::7f00:1",
        ],
    )
    def test_is_public_ip_rejects_deprecated_and_non_global_ipv6_transitions(
        self, addr: str
    ) -> None:
        ip = ipaddress.ip_address(addr)
        assert net_mod.is_public_ip(ip) is False
        assert net_mod.is_public_web_url(f"https://[{addr}]/") is False

    @pytest.mark.parametrize(
        "addr",
        [
            "::ffff:8.8.8.8",
            "64:ff9b::808:808",
            "2606:2800:220:1:248:1893:25c8:1946",
        ],
    )
    def test_is_public_ip_retains_valid_public_ipv6(self, addr: str) -> None:
        assert net_mod.is_public_ip(ipaddress.ip_address(addr)) is True

    def test_redirect_strips_proxy_authorization_case_insensitively_cross_host(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(net_mod, "_pin_public_redirect", lambda _url: True)
        handler = net_mod._PublicWebRedirectHandler()
        req = urllib.request.Request("https://origin.example/start")
        req.add_header("Authorization", "Bearer top-secret")
        req.add_header("Proxy-Authorization", "Basic dXNlcjpwYXNz")
        req.add_unredirected_header("Cookie", "sid=123")
        req.add_header("X-Keep", "yes")

        redirected = handler.redirect_request(
            req,
            fp=None,
            code=302,
            msg="Found",
            headers=req.headers,
            newurl="https://other.example/next",
        )
        assert redirected is not None
        all_keys = {k.casefold() for k in redirected.headers} | {
            k.casefold() for k in redirected.unredirected_hdrs
        }
        assert "authorization" not in all_keys
        assert "proxy-authorization" not in all_keys
        assert "cookie" not in all_keys
        assert redirected.get_header("X-keep") == "yes"

        same_host = handler.redirect_request(
            req,
            fp=None,
            code=302,
            msg="Found",
            headers=req.headers,
            newurl="https://origin.example/next",
        )
        assert same_host is not None
        assert same_host.get_header("Proxy-authorization") == "Basic dXNlcjpwYXNz"


class TestBrowserAndArxivHardening:
    def test_validate_browser_executable_sanitizes_env_and_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        binary = tmp_path / "chromium"
        binary.write_text("", encoding="utf-8")
        monkeypatch.setenv("XAI_API_KEY", "xai-secret-value")
        captured: dict[str, object] = {}

        def fake_run(argv, **kwargs):
            captured["argv"] = list(argv)
            captured["cwd"] = kwargs.get("cwd")
            captured["env"] = kwargs.get("env")
            return SimpleNamespace(returncode=0)

        monkeypatch.setattr(browser_mod.subprocess, "run", fake_run)
        assert browser_mod.validate_browser_executable(str(binary)) is True
        env = captured["env"]
        assert isinstance(env, dict)
        assert "XAI_API_KEY" not in env
        assert captured["cwd"] is not None

    def test_youtube_browser_search_sanitizes_env_and_blocks_downloads(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XAI_API_KEY", "xai-secret-value")
        launch_kwargs: dict[str, object] = {}
        context_kwargs: dict[str, object] = {}

        class FakePage:
            url = "https://www.youtube.com/results?search_query=test"

            def goto(self, *_args, **_kwargs):
                return None

            def wait_for_timeout(self, _ms):
                return None

            def evaluate(self, _script):
                return 20

            def content(self):
                return "<html>ok</html>"

        class FakeContext:
            def new_page(self):
                return FakePage()

            def close(self):
                return None

        class FakeBrowser:
            def new_context(self, **kwargs):
                context_kwargs.update(kwargs)
                return FakeContext()

            def close(self):
                return None

        class FakeChromium:
            executable_path = ""

            def launch(self, **kwargs):
                launch_kwargs.update(kwargs)
                return FakeBrowser()

        fake_sync_api = SimpleNamespace(
            sync_playwright=lambda: nullcontext(SimpleNamespace(chromium=FakeChromium()))
        )
        monkeypatch.setitem(
            __import__("sys").modules,
            "playwright.sync_api",
            fake_sync_api,
        )
        monkeypatch.setattr(
            yt_browser_mod, "PinnedBrowserProxy", lambda: nullcontext("http://127.0.0.1:9")
        )
        monkeypatch.setattr(yt_browser_mod, "install_public_web_route", lambda _ctx: None)

        html = yt_browser_mod._fetch_with_playwright(
            "https://www.youtube.com/results?search_query=test"
        )
        assert html == "<html>ok</html>"
        assert "env" in launch_kwargs
        assert isinstance(launch_kwargs["env"], dict)
        assert "XAI_API_KEY" not in launch_kwargs["env"]
        assert context_kwargs["accept_downloads"] is False
        assert context_kwargs["extra_http_headers"] == {"Accept-Encoding": "identity"}

    def test_arxiv_pdf_rejects_non_default_ports_and_unresolvable_hosts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert arxiv_mod._is_arxiv_pdf_url("https://arxiv.org:8443/pdf/2602.12670.pdf") is False
        assert arxiv_mod._is_arxiv_pdf_url("http://arxiv.org:8080/pdf/2602.12670.pdf") is False
        assert arxiv_mod._is_arxiv_pdf_url("https://arxiv.org:80/pdf/2602.12670.pdf") is False
        assert arxiv_mod._is_arxiv_pdf_url("http://arxiv.org:80/pdf/2602.12670.pdf") is True
        assert arxiv_mod._is_arxiv_pdf_url("https://arxiv.org:443/pdf/2602.12670.pdf") is True
        assert (
            arxiv_mod._https_arxiv_url("http://arxiv.org:80/pdf/2602.12670.pdf")
            == "https://arxiv.org/pdf/2602.12670.pdf"
        )

        called = False

        class FailIfCalledSession:
            def __init__(self):
                self.trust_env = True

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def get(self, *_args, **_kwargs):
                nonlocal called
                called = True
                raise AssertionError("session.get should not be called when DNS fails")

        monkeypatch.setattr("distill.ingestors.papers.arxiv.requests.Session", FailIfCalledSession)
        monkeypatch.setattr("distill.ingestors.papers.arxiv.resolve_public_ip", lambda _url: None)
        assert arxiv_mod._download_arxiv_pdf_bytes("https://arxiv.org/pdf/2602.12670.pdf") == b""
        assert called is False


class TestMcpAndWebConfinementFixes:
    def test_okf_validation_redacts_host_paths_but_keeps_relative_paths(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        workspace = tmp_path / "ws"
        library_dir = workspace / "library"
        bundle_dir = workspace / "output" / "okf-ai"
        library_dir.mkdir(parents=True)
        bundle_dir.mkdir(parents=True)

        cfg = DistillConfig(distill_output_dir=str(library_dir))
        monkeypatch.setattr(mcp_okf, "load_config", lambda: cfg)

        validation = OkfValidationResult(
            root=bundle_dir,
            files_checked=2,
            errors=(OkfIssue("E1", str(bundle_dir), "root issue"),),
            warnings=(OkfIssue("W1", "index.md", "relative issue"),),
        )
        monkeypatch.setattr(mcp_okf, "validate_okf_bundle", lambda *_a, **_kw: validation)

        payload = unwrap_result(mcp_okf.okf_validate("output/okf-ai"))
        assert str(tmp_path) not in json.dumps(payload)
        assert payload["validation"]["root"] == "output/okf-ai"
        assert payload["validation"]["errors"][0]["path"] == "output/okf-ai"
        assert payload["validation"]["warnings"][0]["path"] == "index.md"

    def test_watch_suggest_instructions_uses_agent_safe_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "distill.ingestors.youtube.discovery.discover_videos",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                FileNotFoundError(2, "No such file", str(tmp_path / "secret.env"))
            ),
        )
        suggestion, warning = mcp_watch._suggest_watch_instructions(
            "https://www.youtube.com/@example",
            "Example",
            DistillConfig(distill_output_dir=str(tmp_path / "library")),
        )
        assert suggestion == ""
        assert str(tmp_path) not in warning
        assert "secret.env" not in warning
        assert warning.startswith("Auto-instructions skipped: FileNotFoundError")

    def test_web_routes_do_not_follow_symlinks_outside_library(self, tmp_path: Path) -> None:
        secret = tmp_path / "outside_secret.txt"
        secret.write_text('{"title": "TOP_SECRET_MARKER"}', encoding="utf-8")

        library_dir = tmp_path / "library"
        topic_dir = library_dir / "topics" / "ai"
        channel_dir = topic_dir / "channels" / "chan"
        vid_dir = channel_dir / "videos" / "v1"
        paper_dir = topic_dir / "papers" / "p1"
        vid_dir.mkdir(parents=True)
        paper_dir.mkdir(parents=True)

        links = [
            (vid_dir / "metadata.json", secret),
            (vid_dir / "v1_Insights.md", secret),
            (vid_dir / "v1_Transcript.txt", secret),
            (channel_dir / "channel_context.md", secret),
            (channel_dir / "ai_chan_Synthesis.md", secret),
            (topic_dir / "ai_Topic_Synthesis.md", secret),
            (topic_dir / "ai_Brief.md", secret),
            (paper_dir / "metadata.json", secret),
        ]
        try:
            for link_path, target in links:
                link_path.symlink_to(target)
        except OSError:
            pytest.skip("symlinks require elevated privileges on this Windows host")

        cfg = DistillConfig(distill_output_dir=str(library_dir))
        app = create_web_app(cfg)
        client = TestClient(app, base_url="http://127.0.0.1:8000")

        for route in (
            "/topics/ai",
            "/topics/ai/channels/chan",
            "/topics/ai/channels/chan/videos/v1",
        ):
            response = client.get(route)
            assert response.status_code == 200
            assert "TOP_SECRET_MARKER" not in response.text

    def test_web_routes_ignore_malformed_metadata_json(self, tmp_path: Path) -> None:
        library_dir = tmp_path / "library"
        topic_dir = library_dir / "topics" / "ai"
        vid_dir = topic_dir / "channels" / "chan" / "videos" / "v1"
        paper_dir = topic_dir / "papers" / "p1"
        vid_dir.mkdir(parents=True)
        paper_dir.mkdir(parents=True)
        (vid_dir / "metadata.json").write_text("[]", encoding="utf-8")
        (paper_dir / "metadata.json").write_text("{not-json", encoding="utf-8")

        cfg = DistillConfig(distill_output_dir=str(library_dir))
        client = TestClient(create_web_app(cfg), base_url="http://127.0.0.1:8000")
        assert client.get("/topics/ai").status_code == 200
        assert client.get("/topics/ai/channels/chan").status_code == 200
        assert client.get("/topics/ai/channels/chan/videos/v1").status_code == 200

    def test_confined_write_lock_is_reentrant_and_pinned_to_root(self, tmp_path: Path) -> None:
        nested = tmp_path / "nested" / "state.json"
        with _confined_write_lock(nested, tmp_path), _confined_write_lock(nested, tmp_path):
            atomic_write_confined_text(nested, "ok", tmp_path)
        assert nested.read_text(encoding="utf-8") == "ok"
        lock_file = confined_state_lock_path(nested, tmp_path, "confined-write")
        assert lock_file.parent == tmp_path.absolute()


class TestThemeHardening:
    @pytest.mark.parametrize("slug", ["con", "prn", "aux", "nul", "com1", "lpt9", "con.dark"])
    def test_validate_slug_rejects_windows_reserved_device_names(self, slug: str) -> None:
        with pytest.raises(ValueError):
            theme_mod.validate_slug(slug)

    def test_parse_theme_rejects_deeply_nested_toml_without_recursion_error(self) -> None:
        nested = "a = " + "[" * 1000 + "]" * 1000
        with pytest.raises(ValueError, match="safe depth"):
            theme_mod.parse_theme(nested)

    def test_theme_import_returns_422_on_deeply_nested_json_and_toml(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(theme_mod, "user_themes_dir", lambda: tmp_path / "themes")
        cfg = DistillConfig(distill_output_dir=str(tmp_path / "library"))
        app = create_web_app(cfg)
        token = app.state.theme_token
        client = TestClient(app, base_url="http://127.0.0.1:8000")

        nested_json = "[" * 5000 + "]" * 5000
        resp_json = client.post(
            "/themes/import",
            content=nested_json,
            headers={"x-distill-theme-token": token},
        )
        assert resp_json.status_code == 422

        nested_toml = "a = " + "[" * 1000 + "]" * 1000
        resp_toml = client.post(
            "/themes/import",
            json={"content": nested_toml},
            headers={"x-distill-theme-token": token},
        )
        assert resp_toml.status_code == 422


class TestCostPolicyAuditFixes:
    @pytest.mark.parametrize("bad_value", ["nan", "inf", "-5", float("nan"), float("inf"), True])
    def test_mcp_max_spend_config_rejects_non_finite_negative_and_bool(
        self, bad_value: object
    ) -> None:
        with pytest.raises(ValidationError):
            DistillConfig(distill_mcp_max_spend_per_call=bad_value)  # type: ignore[arg-type]

    def test_capped_tracker_fails_closed_on_mutated_invalid_cap(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cfg = DistillConfig(distill_output_dir=str(tmp_path / "library"))
        object.__setattr__(cfg, "distill_mcp_max_spend_per_call", float("nan"))
        monkeypatch.setattr(mcp_server, "_config", lambda: cfg)
        with pytest.raises(ValueError, match="finite non-negative"):
            mcp_server.capped_tracker()

    def test_eval_propagates_budget_and_cost_policy_errors_across_all_stages(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fixtures = load_fixtures("paper")
        calls: list[str] = []

        def failing_analyze(fixture, _rc, _tracker):
            calls.append(fixture.id)
            raise ProjectedBudgetExceededError(0.05, 0.01)

        with pytest.raises(BudgetExceededError):
            harness_mod.run_model_eval(
                "paper",
                ["x-ai/grok-4.6"],
                anchor="x-ai/grok-4.6",
                judge_model="",
                tracker=CostTracker(budget=0.01),
                analyze=failing_analyze,
            )
        assert len(calls) == 1

        monkeypatch.setattr(
            harness_mod,
            "judge_pairwise",
            lambda *_a, **_kw: (_ for _ in ()).throw(CostPolicyError("no-metered refused")),
        )
        with pytest.raises(CostPolicyError):
            harness_mod._pairwise(
                "cand",
                fixtures[0],
                "out",
                "anchor-model",
                "anchor",
                "judge",
                CostTracker(),
                None,
            )

        monkeypatch.setattr(
            harness_mod,
            "judge_faithfulness",
            lambda *_a, **_kw: (_ for _ in ()).throw(BudgetExceededError(1.0, 0.5)),
        )
        with pytest.raises(BudgetExceededError):
            harness_mod._faithfulness(
                "cand",
                fixtures[0],
                "out",
                "judge",
                CostTracker(),
                None,
            )

    @pytest.mark.parametrize(
        "row",
        [
            {"output": "ok", "cost": "nan", "input_tokens": 1, "output_tokens": 1},
            {"output": "ok", "cost": -0.1, "input_tokens": 1, "output_tokens": 1},
            {"output": "ok", "cost": 0.1, "input_tokens": True, "output_tokens": 1},
            {"output": "ok", "cost": 0.1, "input_tokens": 1, "output_tokens": False},
            {"output": "ok", "cost": 0.1, "input_tokens": "1.5", "output_tokens": 1},
        ],
    )
    def test_eval_cached_analysis_rejects_bool_and_non_finite_values(
        self, row: dict[str, object]
    ) -> None:
        cached = {
            **row,
            "recipe_digest": "r1",
            "reasoning_config_digest": "c1",
        }
        assert harness_mod._cached_analysis(cached, "r1", "c1", identity="m/f") is None

    def test_topic_watch_workflow_budget_and_runtime_entry_cap(self, tmp_path: Path) -> None:
        assert learning_mod._learning_command_from_header("Topic Watch: ai-news") == "topic-watch"
        assert (
            learning_mod._learning_command_from_header("Topic Watch Preview: ai-news")
            == "topic-watch"
        )

        cfg = DistillConfig(
            distill_output_dir=str(tmp_path / "library"),
            distill_cost_workflow_budgets="topic-watch=1.5",
        )
        assert command_cost_mod.budgeted_cost_tracker(cfg, "topic-watch").budget_limit == 1.5
        assert (
            command_cost_mod.budgeted_cost_tracker(
                cfg, "topic-watch", max_budget_usd=0.4
            ).budget_limit
            == 0.4
        )
        uncapped_cfg = DistillConfig(distill_output_dir=str(tmp_path / "library"))
        assert (
            command_cost_mod.budgeted_cost_tracker(
                uncapped_cfg, "topic-watch", max_budget_usd=0.75
            ).budget_limit
            == 0.75
        )

        entry = TopicWatchEntry(
            name="ai-news",
            query="ai agents",
            topic="ai",
            limit=1,
            max_run_cost=1.25,
            monthly_budget=1.0,
        )
        allowed, runtime_cap = topic_watch_mod._topic_watch_budget_allows(
            cfg, entry, ignore_budget=False
        )
        assert allowed is True
        assert runtime_cap == 1.0
        allowed_ignored, cap_ignored = topic_watch_mod._topic_watch_budget_allows(
            cfg, entry, ignore_budget=True
        )
        assert allowed_ignored is True
        assert cap_ignored is None

    def test_bench_enforces_no_metered_on_non_loopback_ollama_and_rejects_inf_rates(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import typer

        cfg = DistillConfig(
            distill_output_dir=str(tmp_path / "library"),
            distill_cost_mode="no-metered",
        )
        monkeypatch.setenv("OLLAMA_BASE_URL", "https://remote-ollama.example.com")
        monkeypatch.setattr(bench_mod, "run_preflight", lambda: None)
        monkeypatch.setattr(bench_mod, "get_config", lambda: cfg)

        app = typer.Typer()
        bench_mod.register(app)
        runner = CliRunner()

        res_text = runner.invoke(app, ["--models", "qwen3.5:27b"])
        assert res_text.exit_code == 1
        assert "no-metered" in res_text.output

        res_json = runner.invoke(app, ["--models", "qwen3.5:27b", "--json"])
        assert res_json.exit_code == 1
        assert "no-metered" in res_json.output

        results_path = tmp_path / "library" / ".distill" / "bench" / "results.jsonl"
        results_path.parent.mkdir(parents=True)
        results_path.write_bytes(
            b'{"model": "inf-m", "decode_tokens_per_second": Infinity}\n'
            + b"[" * 5000
            + b"]" * 5000
            + b"\n"
            + b"\xff\xfe\n"
            + b'{"model": "good-m", "decode_tokens_per_second": 42.5}\n'
        )
        assert bench_mod.stored_decode_rates() == {"good-m": 42.5}

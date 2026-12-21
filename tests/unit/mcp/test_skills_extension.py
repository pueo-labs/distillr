"""MCP Skills extension (SEP-2640, Issue #86) tests.

Verifies that ``distill-mcp`` advertises ``io.modelcontextprotocol/skills`` via
the stable ``mcp`` 2.4+ SDK, serves the verified ``distill-corpus`` wheel bundle
with matching SHA-256 digests and byte sizes, fails closed on a tampered bundle,
and leaves read-only mode, tool inventory, and lazy CLI startup unchanged.
"""

from __future__ import annotations

import asyncio
import hashlib
import subprocess
import sys
from unittest.mock import patch

from mcp.client.client import Client
from mcp.extensions.skills.client import SkillsClientExtension
from mcp.extensions.skills.types import EXTENSION_ID
from mcp_types import BlobResourceContents, TextResourceContents

from distill.agent_skills.bundle import SkillBundleError, load_bundled_skill
from distill.mcp.server import mcp


def test_mcp_skills_extension_advertises_and_serves_verified_bundle() -> None:
    """skills/list, skills/get, and resources/read match the verified wheel bundle."""
    bundle = load_bundled_skill()

    async def _exercise() -> None:
        async with Client(mcp, extensions=[SkillsClientExtension()]) as client:
            skills_client = client.extension(SkillsClientExtension)
            assert skills_client is not None

            assert client.server_capabilities is not None
            assert client.server_capabilities.extensions is not None
            assert EXTENSION_ID in client.server_capabilities.extensions

            listed = await skills_client.list_skills()
            assert len(listed.skills) == 1
            skill = listed.skills[0]
            assert skill.uri == "skill://distill-corpus/SKILL.md"
            assert skill.frontmatter["name"] == "distill-corpus"

            fetched = await skills_client.get_skill(skill.uri)
            assert fetched.skill.uri == skill.uri

            expected_by_uri = {
                f"skill://{bundle.name}/{relative.as_posix()}": (
                    len(payload),
                    f"sha256:{hashlib.sha256(payload).hexdigest()}",
                    payload,
                )
                for relative, payload in bundle.files.items()
            }
            assert isinstance(skill.resources, list)
            actual_uris = [entry.uri for entry in skill.resources]
            assert len(actual_uris) == len(set(actual_uris))
            assert set(actual_uris) == set(expected_by_uri)

            for entry in skill.resources:
                expected_size, expected_digest, expected_bytes = expected_by_uri[entry.uri]
                assert entry.size == expected_size
                assert entry.digest == expected_digest
                read_result = await client.read_resource(entry.uri)
                assert len(read_result.contents) == 1
                item = read_result.contents[0]
                if isinstance(item, TextResourceContents):
                    assert item.text.encode("utf-8") == expected_bytes
                else:
                    assert isinstance(item, BlobResourceContents)
                    import base64

                    assert base64.b64decode(item.blob) == expected_bytes

    asyncio.run(_exercise())


def test_mcp_skills_extension_fails_closed_on_tampered_bundle() -> None:
    """A tampered or invalid bundled skill serves zero skills."""

    async def _exercise() -> None:
        with patch(
            "distill.agent_skills.bundle.load_bundled_skill",
            side_effect=SkillBundleError("tampered"),
        ):
            async with Client(mcp, extensions=[SkillsClientExtension()]) as client:
                skills_client = client.extension(SkillsClientExtension)
                assert skills_client is not None
                listed = await skills_client.list_skills()
                assert listed.skills == []

    asyncio.run(_exercise())


def test_cli_startup_does_not_import_mcp() -> None:
    """Adding MCP Skills must preserve lazy CLI startup without importing mcp."""
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, distill.cli; assert 'mcp' not in sys.modules",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_lean_mcp_profile_exposes_core_tool_subset(monkeypatch) -> None:
    """DISTILL_MCP_PROFILE=lean limits listed tools to the 8 core read/ask/audit tools."""
    from distill.mcp.server import LEAN_MCP_TOOLS, mcp_tool_profile

    monkeypatch.delenv("DISTILL_MCP_PROFILE", raising=False)
    assert mcp_tool_profile() == "full"
    full_names = {tool.name for tool in asyncio.run(mcp.list_tools())}
    assert len(full_names) == 27

    monkeypatch.setenv("DISTILL_MCP_PROFILE", "lean")
    assert mcp_tool_profile() == "lean"
    lean_names = {tool.name for tool in asyncio.run(mcp.list_tools())}
    assert lean_names == set(LEAN_MCP_TOOLS)
    assert len(lean_names) == 8

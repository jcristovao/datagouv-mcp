"""Tool registration and behaviour on a custom udata instance (mocked HTTP)."""

import re

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.types import TextContent
from niquests_mock import MockRouter

from tools import register_tools

_SATELLITE_VARS = ("TABULAR_API_URL", "METRICS_API_URL", "CRAWLER_API_URL")
_RID = "11111111-1111-1111-1111-111111111111"
_DID = "22222222-2222-2222-2222-222222222222"


def _make_mcp() -> MCPServer:
    app = MCPServer()
    register_tools(app)
    return app


@pytest.fixture
def custom_instance(monkeypatch):
    for var in (*_SATELLITE_VARS, "UDATA_SITE_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("UDATA_API_URL", "https://dados.gov.pt/api/")
    monkeypatch.setenv("UDATA_PORTAL_NAME", "dados.gov.pt")
    monkeypatch.delenv("LOCAL_QUERY_MAX_BYTES", raising=False)


@pytest.fixture
def no_local_query(custom_instance, monkeypatch):
    """Custom instance with the local query fallback disabled."""
    monkeypatch.setenv("LOCAL_QUERY_MAX_BYTES", "0")


async def _tools_by_name(app: MCPServer) -> dict:
    return {tool.name: tool for tool in await app.list_tools()}


async def test_default_registers_all_tools(monkeypatch):
    monkeypatch.delenv("UDATA_API_URL", raising=False)
    tools = await _tools_by_name(_make_mcp())
    assert {"query_resource_data", "get_metrics", "get_resource_info"} <= set(tools)
    assert len(tools) == 10


async def test_custom_instance_skips_metrics_and_queries_locally(custom_instance):
    tools = await _tools_by_name(_make_mcp())
    assert "get_metrics" not in tools
    assert "query_resource_data" in tools
    assert len(tools) == 9
    description = tools["query_resource_data"].description
    assert "Tabular API" not in description
    assert "files up to 25 MB" in description
    for name in ("list_dataset_resources", "get_resource_info"):
        assert "Tabular API" not in tools[name].description
        assert "up to 25 MB" in tools[name].description


async def test_custom_instance_without_local_query(no_local_query):
    tools = await _tools_by_name(_make_mcp())
    assert "query_resource_data" not in tools
    assert "get_metrics" not in tools
    assert "get_resource_info" in tools
    assert len(tools) == 8
    for tool in tools.values():
        assert "query_resource_data" not in (tool.description or "")


@pytest.mark.parametrize(
    "var_name,tool_name",
    [("TABULAR_API_URL", "query_resource_data"), ("METRICS_API_URL", "get_metrics")],
)
async def test_custom_instance_registers_configured_satellites(
    custom_instance, monkeypatch, var_name, tool_name
):
    monkeypatch.setenv(var_name, "https://satellite.example.org/api/")
    tools = await _tools_by_name(_make_mcp())
    assert tool_name in tools


async def test_custom_instance_descriptions_name_portal(custom_instance):
    tools = await _tools_by_name(_make_mcp())
    for tool in tools.values():
        assert "data.gouv.fr" not in (tool.description or "")
        assert "{" not in (tool.description or "")
    assert "on dados.gov.pt" in tools["search_datasets"].description
    assert "on dados.gov.pt" in tools["search_organizations"].description
    assert "dados.gov.pt catalog" in tools["search_dataservices"].description


async def test_custom_instance_with_tabular_keeps_query_resource_data_hints(
    custom_instance, monkeypatch
):
    monkeypatch.setenv("TABULAR_API_URL", "https://tabular.example.org/api/")
    tools = await _tools_by_name(_make_mcp())
    for name in ("search_datasets", "list_dataset_resources", "get_resource_info"):
        assert "query_resource_data" in tools[name].description


async def test_default_descriptions_name_data_gouv(monkeypatch):
    monkeypatch.delenv("UDATA_API_URL", raising=False)
    tools = await _tools_by_name(_make_mcp())
    assert (
        tools["search_datasets"]
        .description.strip()
        .startswith("Search for datasets on data.gouv.fr by keywords.")
    )


async def test_get_resource_info_skips_unavailable_satellites(
    no_local_query, niquests_mock: MockRouter
):
    """Only the core API is called; no Tabular or Crawler request is made."""
    niquests_mock.get(
        re.compile(rf"https://dados\.gov\.pt/api/2/datasets/resources/{_RID}/")
    ).respond(
        json={
            "resource": {"id": _RID, "title": "contratos.csv", "format": "csv"},
            "dataset_id": _DID,
        }
    )
    niquests_mock.get(
        re.compile(rf"https://dados\.gov\.pt/api/1/datasets/{_DID}/")
    ).respond(json={"id": _DID, "title": "Contratos públicos"})

    result = await _make_mcp().call_tool("get_resource_info", {"resource_id": _RID})
    assert isinstance(result.content[0], TextContent)  # type: ignore
    text = result.content[0].text  # type: ignore

    assert "Resource Information: contratos.csv" in text
    assert "Dataset: Contratos públicos" in text
    assert "Tabular API availability" not in text
    assert "Tabular API: not available on dados.gov.pt" in text
    assert len(niquests_mock.calls) == 2


async def test_get_resource_info_says_if_file_can_be_queried(
    custom_instance, niquests_mock: MockRouter
):
    niquests_mock.get(
        re.compile(rf"https://dados\.gov\.pt/api/2/datasets/resources/{_RID}/")
    ).respond(
        json={
            "resource": {"id": _RID, "title": "big.csv", "format": "csv"},
            "dataset_id": None,
        }
    )
    result = await _make_mcp().call_tool("get_resource_info", {"resource_id": _RID})
    text = result.content[0].text  # type: ignore
    assert "✅ Can be queried with query_resource_data (csv file)" in text
    assert "Tabular API" not in text
    assert len(niquests_mock.calls) == 1

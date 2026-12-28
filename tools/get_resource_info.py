import niquests
from mcp.server.mcpserver import MCPServer

from helpers import (
    crawler_api_client,
    datagouv_api_client,
    env_config,
    local_tabular_client,
    portal_text,
)
from helpers.logging import log_tool
from helpers.mcp_tool_defaults import READ_ONLY_EXTERNAL_API_TOOL
from tools import query_resource_data


def _summary() -> str:
    backend = query_resource_data.backend()
    if backend == "tabular":
        return (
            "Returns format, size, MIME type, URL, and checks Tabular API availability.\n"
            "Helps decide whether to use query_resource_data (if Tabular API is available)\n"
            "or fetch the raw file URL directly for unsupported formats or large files."
        )
    if backend == "local":
        limit = local_tabular_client.format_size(local_tabular_client.max_bytes())
        return (
            "Returns format, size, MIME type and URL.\n"
            f"Helps decide whether to use query_resource_data (CSV/XLSX files up to {limit})\n"
            "or fetch the raw file URL directly for other formats or larger files."
        )
    return (
        "Returns format, size, MIME type and URL.\n"
        "Use it to check a file before fetching the raw file URL directly."
    )


def _local_query_hint(resource: dict) -> str:
    """Say whether query_resource_data can read this file without a Tabular API."""
    file_format = local_tabular_client.detect_format(resource)
    if not file_format:
        return (
            "⚠️  Format not supported by query_resource_data "
            "(fetch the resource URL directly)"
        )
    limit = local_tabular_client.max_bytes()
    filesize = resource.get("filesize")
    if isinstance(filesize, int) and filesize > limit:
        return (
            "⚠️  Too large for query_resource_data "
            f"(limit {local_tabular_client.format_size(limit)}); "
            "fetch the resource URL directly"
        )
    return f"✅ Can be queried with query_resource_data ({file_format} file)"


def register_get_resource_info_tool(mcp: MCPServer) -> None:
    @mcp.tool(
        title="Get resource info",
        annotations=READ_ONLY_EXTERNAL_API_TOOL,
    )
    @log_tool
    @portal_text.describe(summary=_summary())
    async def get_resource_info(resource_id: str) -> str:
        """
        Get detailed information about a specific resource (file).

        {summary}
        """
        try:
            # Get full resource data from API v2
            resource_data = await datagouv_api_client.get_resource_details(resource_id)
            resource = resource_data.get("resource", {})
            if not resource.get("id"):
                return f"Error: Resource with ID '{resource_id}' not found."

            resource_title = resource.get("title") or resource.get("name") or "Unknown"

            content_parts = [
                f"Resource Information: {resource_title}",
                "",
                f"Resource ID: {resource_id}",
            ]

            if resource.get("format"):
                content_parts.append(f"Format: {resource.get('format')}")

            if resource.get("filesize"):
                size = resource.get("filesize")
                if isinstance(size, int):
                    # Format size in human-readable format
                    if size < 1024:
                        size_str = f"{size} B"
                    elif size < 1024 * 1024:
                        size_str = f"{size / 1024:.1f} KB"
                    elif size < 1024 * 1024 * 1024:
                        size_str = f"{size / (1024 * 1024):.1f} MB"
                    else:
                        size_str = f"{size / (1024 * 1024 * 1024):.1f} GB"
                    content_parts.append(f"Size: {size_str}")

            if resource.get("mime"):
                content_parts.append(f"MIME type: {resource.get('mime')}")

            if resource.get("type"):
                content_parts.append(f"Type: {resource.get('type')}")

            if resource.get("url"):
                content_parts.append("")
                content_parts.append(f"URL: {resource.get('url')}")

            if resource.get("description"):
                content_parts.append("")
                content_parts.append(f"Description: {resource.get('description')}")

            # Dataset information
            dataset_id = resource_data.get("dataset_id")
            if dataset_id:
                content_parts.append("")
                content_parts.append(f"Dataset ID: {dataset_id}")
                try:
                    dataset_meta = await datagouv_api_client.get_dataset_metadata(
                        str(dataset_id)
                    )
                    if dataset_meta.get("title"):
                        content_parts.append(f"Dataset: {dataset_meta.get('title')}")
                except Exception:  # noqa: BLE001, S110
                    pass

            # Check if resource is available via Tabular API
            if env_config.is_available("tabular_api"):
                content_parts.append("")
                content_parts.append("Tabular API availability:")
                try:
                    # Check if resource is in the exceptions list (large files with special support)
                    is_exception = False
                    if env_config.is_available("crawler_api"):
                        is_exception = await crawler_api_client.is_in_exceptions_list(
                            resource_id
                        )

                    # Try to get profile to check if it's tabular
                    profile_url = f"{env_config.get_base_url('tabular_api')}resources/{resource_id}/profile/"
                    async with niquests.AsyncSession() as session:
                        resp = await session.get(profile_url, timeout=10.0)
                        if resp.status_code == 200:
                            if is_exception:
                                content_parts.append(
                                    "✅ Available via Tabular API (large file exception)"
                                )
                            else:
                                content_parts.append(
                                    "✅ Available via Tabular API (can be queried)"
                                )
                        else:
                            content_parts.append(
                                "⚠️  Not available via Tabular API (may not be tabular data)"
                            )
                except Exception:  # noqa: BLE001
                    content_parts.append("⚠️  Could not check Tabular API availability")
            elif query_resource_data.backend() == "local":
                content_parts.append("")
                content_parts.append("Query availability:")
                content_parts.append(_local_query_hint(resource))
            else:
                content_parts.append("")
                content_parts.append(
                    f"Tabular API: not available on {env_config.get_portal_name()} "
                    "(fetch the resource URL directly)"
                )

            return "\n".join(content_parts)

        except niquests.HTTPError as e:
            status = e.response.status_code if e.response is not None else None
            if status is not None:
                return f"Error: HTTP {status} - {e!s}"
            return f"Error: {e!s}"
        except Exception as e:  # noqa: BLE001
            return f"Error: {e!s}"

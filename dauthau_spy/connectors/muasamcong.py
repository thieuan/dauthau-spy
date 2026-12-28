"""Compatibility re-export shim; implementation lives in dauthau_spy.muasamcong."""

from dauthau_spy.muasamcong import (
    MSC_HEADERS,
    MSC_MAX_PAGE_SIZE,
    MUASAMCONG_BASE_URL,
    MUASAMCONG_PORTAL_GUEST,
    MUASAMCONG_SEARCH_ENDPOINT,
    MUASAMCONG_SEARCH_PAGE,
    MuasamcongConnector,
    build_detail_url,
    build_plan_search_url,
    build_search_payload,
    build_search_url,
    extract_locations,
    legacy_ssl_context,
    normalize_msc_item,
    parse_msc_date,
)

__all__ = [
    "MSC_HEADERS",
    "MSC_MAX_PAGE_SIZE",
    "MUASAMCONG_BASE_URL",
    "MUASAMCONG_PORTAL_GUEST",
    "MUASAMCONG_SEARCH_ENDPOINT",
    "MUASAMCONG_SEARCH_PAGE",
    "MuasamcongConnector",
    "build_detail_url",
    "build_plan_search_url",
    "build_search_payload",
    "build_search_url",
    "extract_locations",
    "legacy_ssl_context",
    "normalize_msc_item",
    "parse_msc_date",
]

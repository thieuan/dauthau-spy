"""Unified muasamcong.mof.gov.vn integration module for dauthau-spy."""

from dauthau_spy.muasamcong.ai_client import chat_json, extract_json_object, get_ai_config
from dauthau_spy.muasamcong.client import (
    FILE_SHARE_PREFIX,
    MSC_HEADERS,
    MSC_MAX_PAGE_SIZE,
    MUASAMCONG_BASE_URL,
    MUASAMCONG_PORTAL_GUEST,
    MUASAMCONG_SEARCH_ENDPOINT,
    MUASAMCONG_SEARCH_PAGE,
    build_detail_url,
    build_file_download_url,
    build_plan_search_url,
    build_search_payload,
    build_search_url,
    check_json_response,
    fetch_provinces,
    legacy_ssl_context,
    make_client,
    parse_msc_date,
    post_portal_service,
)
from dauthau_spy.muasamcong.hsmt import (
    EVAL_FIN_LABELS,
    EVAL_TECH_LABELS,
    HSMT_DETAIL_PATH,
    crawl_stem_details_into_db,
    download_msc_file,
    fetch_all_tbmt_search_metadata,
    fetch_hsmt_detail,
    parse_hsmt_detail,
)
from dauthau_spy.muasamcong.normalize import (
    CATEGORY_LABELS,
    classify_tender,
    extract_locations,
    format_vnd,
    normalize_msc_item,
    tender_key,
)
from dauthau_spy.muasamcong.quotes import (
    QUOTE_BID_FORMS,
    fetch_quote_decision_file,
    fetch_quote_detail,
    search_quotes,
)


def __getattr__(name: str) -> object:
    if name == "MuasamcongConnector":
        from dauthau_spy.muasamcong.connector import MuasamcongConnector

        return MuasamcongConnector
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CATEGORY_LABELS",
    "EVAL_FIN_LABELS",
    "EVAL_TECH_LABELS",
    "FILE_SHARE_PREFIX",
    "HSMT_DETAIL_PATH",
    "MSC_HEADERS",
    "MSC_MAX_PAGE_SIZE",
    "MUASAMCONG_BASE_URL",
    "MUASAMCONG_PORTAL_GUEST",
    "MUASAMCONG_SEARCH_ENDPOINT",
    "MUASAMCONG_SEARCH_PAGE",
    "QUOTE_BID_FORMS",
    "MuasamcongConnector",
    "build_detail_url",
    "build_file_download_url",
    "build_plan_search_url",
    "build_search_payload",
    "build_search_url",
    "chat_json",
    "check_json_response",
    "classify_tender",
    "crawl_stem_details_into_db",
    "download_msc_file",
    "extract_json_object",
    "extract_locations",
    "fetch_all_tbmt_search_metadata",
    "fetch_hsmt_detail",
    "fetch_provinces",
    "fetch_quote_decision_file",
    "fetch_quote_detail",
    "format_vnd",
    "get_ai_config",
    "legacy_ssl_context",
    "make_client",
    "normalize_msc_item",
    "parse_hsmt_detail",
    "parse_msc_date",
    "post_portal_service",
    "search_quotes",
    "tender_key",
]

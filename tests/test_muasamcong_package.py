import httpx
import pytest

from dauthau_spy.models import NoticeType
from dauthau_spy.muasamcong import (
    MSC_MAX_PAGE_SIZE,
    build_file_download_url,
    build_search_payload,
    check_json_response,
    extract_json_object,
    normalize_msc_item,
    tender_key,
)


def test_tender_key_handles_missing_version_and_empty_dict():
    assert tender_key({"notifyNoStand": "IB26-01"}) == "IB26-01"
    assert tender_key({"notifyNo": "IB26"}) == "IB26-00"
    assert tender_key({}) == ""


def test_build_file_download_url_quotes_file_id():
    url = build_file_download_url("abc/def?x=1")
    assert url.endswith("/abc%2Fdef%3Fx%3D1")
    assert build_file_download_url("") == ""


def test_check_json_response_rejects_html_and_recaptcha():
    html_resp = httpx.Response(200, text="<!DOCTYPE html><html>blocked</html>")
    with pytest.raises(PermissionError):
        check_json_response(html_resp)

    captcha_resp = httpx.Response(200, text='{"error":"grecaptcha required"}')
    with pytest.raises(PermissionError):
        check_json_response(captcha_resp)

    forbidden_resp = httpx.Response(403, text="Forbidden")
    with pytest.raises(PermissionError):
        check_json_response(forbidden_resp)

    ok_resp = httpx.Response(
        200,
        json={"page": {"content": []}},
        request=httpx.Request("POST", "https://muasamcong.mof.gov.vn"),
    )
    assert check_json_response(ok_resp) == {"page": {"content": []}}


def test_extract_json_object_supports_plain_fenced_and_embedded():
    assert extract_json_object('{"a": 1}') == {"a": 1}
    assert extract_json_object("```json\n{\"b\": 2}\n```") == {"b": 2}
    assert extract_json_object("Here is output: {\"c\": 3} done.") == {"c": 3}
    with pytest.raises(ValueError):
        extract_json_object("no json here")


def test_build_search_payload_supports_bid_forms_and_khlcnt():
    payload = build_search_payload(
        keyword="STEM",
        notice_type=NoticeType.YCBG,
        bid_forms=["HHDVK"],
        page_size=99,
    )
    assert payload[0]["pageSize"] == MSC_MAX_PAGE_SIZE
    filters = {f["fieldName"]: f["fieldValues"] for f in payload[0]["query"][0]["filters"]}
    assert filters["type"] == ["es-ycbg"]
    assert filters["bidForm"] == ["HHDVK"]

    khlcnt = normalize_msc_item(
        {"id": "p1", "planNo": "PL2600999", "name": "KH mua sắm STEM"},
        notice_type=NoticeType.KHLCNT,
    )
    assert khlcnt.external_id == "PL2600999"
    assert khlcnt.notice_type == NoticeType.KHLCNT
    assert "es-plan-project-p" in khlcnt.url

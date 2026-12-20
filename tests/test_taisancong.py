from dauthau_spy.connectors.taisancong import parse_rss_xml
from dauthau_spy.models import NoticeType, SourceId

SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Tài sản công</title>
    <item>
      <guid isPermaLink="true">https://taisancong.vn/so-tai-chinh-ban-dau-gia-xe-o-to-58430.html</guid>
      <title>Sở Tài chính Hà Nội: Thông báo bán đấu giá xe ô tô với giá khởi điểm 450.000.000 đồng</title>
      <description>&lt;p&gt;Bán đấu giá tài sản công&lt;/p&gt;</description>
      <pubDate>Sat, 19 Dec 2026 09:30:00 +0700</pubDate>
    </item>
    <item>
      <guid>javascript:alert(1)</guid>
      <title>XSS Link</title>
      <description>Should be dropped</description>
    </item>
  </channel>
</rss>
"""


def test_parse_rss_xml_extracts_fields_and_blocks_unsafe_url():
    items = parse_rss_xml(SAMPLE_RSS, NoticeType.DAU_GIA)
    assert len(items) == 1
    item = items[0]
    assert item.source == SourceId.TAISANCONG
    assert item.notice_type == NoticeType.DAU_GIA
    assert item.external_id == "TSC-58430"
    assert item.buyer == "Sở Tài chính Hà Nội"
    assert "450.000.000" in item.price
    assert item.published_at is not None

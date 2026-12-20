"""Connector registry (muasamcong.mof.gov.vn)."""

from dauthau_spy.connectors.base import BaseConnector
from dauthau_spy.connectors.muasamcong import MuasamcongConnector
from dauthau_spy.models import SourceId


def default_connectors() -> dict[SourceId, BaseConnector]:
    return {
        SourceId.MUASAMCONG: MuasamcongConnector(),
    }

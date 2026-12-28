"""Connector registry (muasamcong.mof.gov.vn)."""

from dauthau_spy.connectors.base import BaseConnector
from dauthau_spy.models import SourceId
from dauthau_spy.muasamcong.connector import MuasamcongConnector


def default_connectors() -> dict[SourceId, BaseConnector]:
    return {
        SourceId.MUASAMCONG: MuasamcongConnector(),
    }

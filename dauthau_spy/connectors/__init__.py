"""Connector registry."""

from dauthau_spy.connectors.base import BaseConnector
from dauthau_spy.connectors.dauthau_info import DauthauInfoConnector
from dauthau_spy.connectors.muasamcong import MuasamcongConnector
from dauthau_spy.connectors.taisancong import TaisancongConnector
from dauthau_spy.models import SourceId


def default_connectors() -> dict[SourceId, BaseConnector]:
    return {
        SourceId.TAISANCONG: TaisancongConnector(),
        SourceId.MUASAMCONG: MuasamcongConnector(),
        SourceId.DAUTHAU_INFO: DauthauInfoConnector(),
    }

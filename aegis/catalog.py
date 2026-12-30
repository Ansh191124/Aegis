"""The scenarios the twin can be started with."""
from __future__ import annotations

from dataclasses import dataclass

from . import india, scenario
from .model import Network, Train

NETWORKS = {
    "india": "Indian Railways trunk corridors (stylised)",
    "synthetic": "Synthetic two-line grid",
}


@dataclass(frozen=True)
class Built:
    network: str
    label: str
    net: Network
    services: list[Train]
    start: int  # where the twin clock begins, in seconds from the start of the timetable
    geo: bool  # nodes carry real latitude and longitude


def build(network: str = "india", trains: int = 400, seed: int = 1, columns: int = 7) -> Built:
    if network == "india":
        net = india.network()
        return Built(network, NETWORKS[network], net, india.trains(net, trains, seed), india.START, True)
    if network == "synthetic":
        net = scenario.network(columns, seed)
        return Built(network, NETWORKS[network], net, scenario.trains(net, trains, seed), 3600, False)
    raise ValueError(f"unknown network {network!r}; choose one of {sorted(NETWORKS)}")

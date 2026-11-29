import pytest

from coordinator.app.a2a_client import enrolled_endpoint


@pytest.mark.parametrize("endpoint", ["https://agent.example/rpc", "https://agent.example:443/rpc"])
def test_enrolled_origin_allows_its_interfaces(endpoint):
    assert enrolled_endpoint(endpoint, "https://agent.example")


@pytest.mark.parametrize("endpoint", [
    "https://agent.example.attacker.invalid/rpc", "https://agent.example@127.0.0.1/rpc",
    "http://agent.example/rpc", "https://agent.example:8443/rpc", "https://agent.example/rpc?target=other",
    "https://agent.example/rpc/../private", "https://agent.example/rpc%2f..%2fprivate",
    "https://agent.example/rpc-other"])
def test_agent_card_cannot_expand_an_enrolled_endpoint(endpoint):
    assert not enrolled_endpoint(endpoint, "https://agent.example/rpc")

from dataclasses import dataclass


@dataclass(frozen=True)
class Network:
    key: str
    caip2: str
    chain_id: int
    usdc: str
    v1_name: str
    label: str
    funds: str


BASE_SEPOLIA = Network(
    key="base-sepolia",
    caip2="eip155:84532",
    chain_id=84532,
    usdc="0x036CbD53842c5426634e7929541eC2318f3dCF7e",
    v1_name="base-sepolia",
    label="Base Sepolia testnet",
    funds="test",
)

BASE = Network(
    key="base",
    caip2="eip155:8453",
    chain_id=8453,
    usdc="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
    v1_name="base",
    label="Base mainnet",
    funds="real",
)

_NETWORKS = {n.key: n for n in (BASE_SEPOLIA, BASE)}

NETWORK_KEYS = tuple(_NETWORKS)


def network_for(key: str) -> Network:
    try:
        return _NETWORKS[key]
    except KeyError:
        raise ValueError(f"unsupported wallet network: {key}") from None


def network_for_v1_name(name: str) -> Network | None:
    return next((n for n in _NETWORKS.values() if n.v1_name == name), None)


def network_for_caip2(caip2: str) -> Network | None:
    return next((n for n in _NETWORKS.values() if n.caip2 == caip2), None)

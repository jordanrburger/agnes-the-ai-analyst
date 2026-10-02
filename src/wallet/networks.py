from dataclasses import dataclass


@dataclass(frozen=True)
class Network:
    key: str
    caip2: str
    chain_id: int
    usdc: str
    v1_name: str


BASE_SEPOLIA = Network(
    key="base-sepolia",
    caip2="eip155:84532",
    chain_id=84532,
    usdc="0x036CbD53842c5426634e7929541eC2318f3dCF7e",
    v1_name="base-sepolia",
)

_NETWORKS = {BASE_SEPOLIA.key: BASE_SEPOLIA}


def network_for(key: str) -> Network:
    try:
        return _NETWORKS[key]
    except KeyError:
        raise ValueError(f"unsupported wallet network: {key}") from None

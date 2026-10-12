"""TCRD-296: `variables.tf` defaults + the Postgres side-car compose overlay
consume the VM-derived sizing (`tests/test_startup_vm_sizing.py` covers the
startup-script arithmetic itself).

``docker compose config`` is not reliably available in CI, so the overlay's
structure is validated with PyYAML instead of a real compose merge (see
``tests/test_extraction_overlay_compose_merge.py`` for the docker-available
functional variant used elsewhere in this suite).
"""

from pathlib import Path

import yaml

MODULE = Path("infra/modules/customer-instance")
VARIABLES_TF = MODULE / "variables.tf"
OVERLAY = Path("docker-compose.postgres-host-mount.yml")


class _ComposeTagTolerantLoader(yaml.SafeLoader):
    """SafeLoader that tolerates the Compose-spec merge tags (``!override``,
    ``!reset``) PyYAML has no builtin constructor for — same idiom as
    ``tests/test_compose_overlays_parse.py`` (that file's own duplicate-key
    guard already covers every ``docker-compose*.yml``, this one only needs
    the tags not to blow up ``yaml.safe_load``)."""


def _passthrough_tag(loader: yaml.SafeLoader, tag_suffix: str, node: yaml.Node):
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return loader.construct_scalar(node)


_ComposeTagTolerantLoader.add_multi_constructor("!", _passthrough_tag)


def _load(path: Path) -> dict:
    return yaml.load(path.read_text(), Loader=_ComposeTagTolerantLoader)


def _block(text: str, variable: str) -> str:
    marker = f'variable "{variable}"'
    assert marker in text, f"{marker} not found in variables.tf"
    return text.split(marker, 1)[1].split("\nvariable ", 1)[0]


def test_prod_instance_mem_limits_default_to_auto():
    tf = VARIABLES_TF.read_text()
    block = _block(tf, "prod_instance")
    assert 'app_mem_limit       = optional(string, "auto")' in block
    assert 'scheduler_mem_limit = optional(string, "auto")' in block
    assert 'extraction_worker_mem_limit = optional(string, "auto")' in block


def test_dev_instances_mem_limits_default_to_auto():
    tf = VARIABLES_TF.read_text()
    block = _block(tf, "dev_instances")
    assert 'app_mem_limit       = optional(string, "auto")' in block
    assert 'scheduler_mem_limit = optional(string, "auto")' in block
    assert 'extraction_worker_mem_limit = optional(string, "auto")' in block


def test_overlay_command_sets_every_derived_and_fixed_knob():
    doc = _load(OVERLAY)
    command = doc["services"]["postgres"]["command"]
    # command is ["postgres", "-c", "flag=value", "-c", "flag=value", ...]
    flags = dict(item.split("=", 1) for item in command[2::2])
    assert flags["shared_buffers"] == "${AGNES_PG_SHARED_BUFFERS:-256MB}"
    assert flags["effective_cache_size"] == "${AGNES_PG_EFFECTIVE_CACHE_SIZE:-1GB}"
    assert flags["work_mem"] == "${AGNES_PG_WORK_MEM:-16MB}"
    assert flags["maintenance_work_mem"] == "${AGNES_PG_MAINTENANCE_WORK_MEM:-256MB}"
    assert flags["max_parallel_workers_per_gather"] == "${AGNES_PG_MAX_PARALLEL_WORKERS_PER_GATHER:-2}"
    # Derived from extraction_worker_replicas, not RAM (TCRD-296 gap #76);
    # :-100 matches Postgres' own stock default.
    assert flags["max_connections"] == "${AGNES_PG_MAX_CONNECTIONS:-100}"
    # Fixed knobs — literals, not env-var indirected, because they never vary
    # with VM size.
    assert flags["max_wal_size"] == "8GB"
    assert flags["wal_compression"] == "on"
    assert flags["random_page_cost"] == "1.1"
    assert flags["jit"] == "off"


def test_startup_script_writes_the_same_env_var_names_the_overlay_reads():
    """The overlay's `${AGNES_PG_*}` references must match names the startup
    script actually writes into `.env` — a rename on one side alone would
    silently fall through to the overlay's own hardcoded `:-` default on
    every VM."""
    tpl = (MODULE / "startup-script.sh.tpl").read_text()
    doc = _load(OVERLAY)
    postgres = doc["services"]["postgres"]
    referenced = {postgres["shm_size"].split(":-")[0].strip("${}")}
    for item in postgres["command"][2::2]:
        _, value = item.split("=", 1)
        if value.startswith("${"):
            referenced.add(value.split(":-")[0].strip("${}"))
    for name in referenced:
        assert f"{name}=$" in tpl, f"startup script never writes {name} into .env"

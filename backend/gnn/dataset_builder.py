"""Build training datasets from infrastructure graphs."""
from __future__ import annotations

import logging
import pickle
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import networkx as nx

logger = logging.getLogger(__name__)

PROVIDERS = ["aws", "gcp", "azure"]
RESOURCE_TYPES = {
    "aws": ["vpc", "subnet", "security_group", "ec2_instance", "rds_instance", "s3_bucket", "iam_role", "load_balancer", "lambda", "eks_cluster", "route_table", "nat_gateway"],
    "gcp": ["vpc", "subnet", "firewall", "compute_instance", "sql_instance", "storage_bucket", "service_account", "load_balancer", "cloud_function", "gke_cluster"],
    "azure": ["virtual_network", "subnet", "network_security_group", "vm", "sql_database", "storage_account", "managed_identity", "load_balancer", "function_app", "aks_cluster"],
}


@dataclass
class InfraNode:
    id: str
    name: str
    type: str
    provider: str
    region: str
    attributes: dict = field(default_factory=dict)
    tags: dict = field(default_factory=dict)
    monthly_cost: float = 0.0
    drift_frequency: float = 0.0
    compliance_score: float = 100.0


@dataclass
class InfraEdge:
    source: str
    target: str
    relationship: str
    edge_type: str


@dataclass
class TrainingSample:
    graph_id: str
    nodes: list
    edges: list  # [[src_idx, tgt_idx, type_encoded]]
    changed_node_idx: int
    affected_node_indices: list
    disruption_probabilities: list


def generate_synthetic_graph(seed: int = 42) -> tuple[nx.DiGraph, list[InfraNode], list[InfraEdge]]:
    """Generate a single synthetic infrastructure graph."""
    rng = random.Random(seed)
    provider = rng.choice(PROVIDERS)
    g = nx.DiGraph()
    nodes: list[InfraNode] = []
    edges: list[InfraEdge] = []
    counter = [0]
    def nid(prefix):
        counter[0] += 1
        return f"{prefix}-{counter[0]:06d}"
    vpc = InfraNode(id=nid("vpc"), name="main-vpc", type="vpc", provider=provider, region="us-east-1", attributes={"cidr_block": "10.0.0.0/16"})
    nodes.append(vpc)
    g.add_node(vpc.id, type=vpc.type, name=vpc.name, region=vpc.region)
    for i in range(rng.randint(2, 5)):
        sub = InfraNode(id=nid("subnet"), name=f"subnet-{i}", type="subnet", provider=provider, region="us-east-1", attributes={"cidr_block": f"10.0.{i}.0/24", "vpc_id": vpc.id})
        nodes.append(sub)
        g.add_node(sub.id, type=sub.type, name=sub.name, region=sub.region)
        edges.append(InfraEdge(sub.id, vpc.id, "belongs_to", "explicit"))
        g.add_edge(sub.id, vpc.id)
    for i in range(rng.randint(1, 3)):
        sg = InfraNode(id=nid("sg"), name=f"sg-{i}", type="security_group", provider=provider, region="us-east-1", attributes={"vpc_id": vpc.id})
        nodes.append(sg)
        g.add_node(sg.id, type=sg.type, name=sg.name, region=sg.region)
        edges.append(InfraEdge(sg.id, vpc.id, "scopes", "explicit"))
        g.add_edge(sg.id, vpc.id)
    for i in range(rng.randint(2, 5)):
        instance = InfraNode(id=nid("i"), name=f"i-{i}", type="ec2_instance" if provider == "aws" else "compute_instance" if provider == "gcp" else "vm", provider=provider, region="us-east-1", attributes={"instance_type": rng.choice(["t3.micro", "t3.medium"])})
        nodes.append(instance)
        g.add_node(instance.id, type=instance.type, name=instance.name, region=instance.region)
        edges.append(InfraEdge(instance.id, sg.id, "protected_by", "sg_ref"))
        g.add_edge(instance.id, sg.id)
    return g, nodes, edges


def build_sample(seed: int = 42) -> TrainingSample:
    """Build a single training sample with ground truth."""
    g, nodes, edges = generate_synthetic_graph(seed)
    if len(nodes) < 3:
        return build_sample(seed + 1)
    changed_idx = random.randint(0, len(nodes) - 1)
    affected = []
    visited = {changed_idx: 0}
    queue = [changed_idx]
    node_ids = [n.id for n in nodes]
    while queue:
        cur = queue.pop(0)
        cur_id = node_ids[cur]
        for succ in g.successors(cur_id):
            succ_idx = node_ids.index(succ) if succ in node_ids else None
            if succ_idx is not None and succ_idx not in visited:
                visited[succ_idx] = visited[cur] + 1
                affected.append((succ_idx, visited[succ_idx]))
                queue.append(succ_idx)
    disruption_probs = []
    for _, dist in affected:
        base = max(0.1, 0.95 ** dist)
        prob = min(1.0, base * (1 + random.gauss(0, 0.1)))
        disruption_probs.append(max(0.0, min(1.0, prob)))
    id_to_idx = {n.id: i for i, n in enumerate(nodes)}
    edge_index = []
    edge_type_map = {"explicit": 0, "implicit": 1, "sg_ref": 2, "data_source": 3}
    for e in edges:
        si = id_to_idx.get(e.source)
        ti = id_to_idx.get(e.target)
        if si is not None and ti is not None:
            et = edge_type_map.get(e.edge_type, 0)
            edge_index.append([si, ti, et])
    return TrainingSample(
        graph_id=f"synth-{seed}",
        nodes=[asdict(n) for n in nodes],
        edges=edge_index,
        changed_node_idx=changed_idx,
        affected_node_indices=[i for i, _ in affected],
        disruption_probabilities=disruption_probs,
    )


def generate_dataset(num_graphs: int, output_path: str):
    """Generate a dataset of training samples and save to disk."""
    import json
    samples = [build_sample(seed=i) for i in range(num_graphs)]
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump([asdict(s) for s in samples], f)
    logger.info(f"Saved {len(samples)} samples to {output_path}")
    return samples

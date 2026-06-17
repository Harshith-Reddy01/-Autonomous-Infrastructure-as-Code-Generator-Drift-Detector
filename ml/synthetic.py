"""
Synthetic Infrastructure Graph Generator
Generates realistic cloud infrastructure graphs for GNN training.
"""
from __future__ import annotations

import argparse
import json
import logging
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


PROVIDERS = ["aws", "gcp", "azure"]
RESOURCE_TYPES = {
    "aws": ["vpc", "subnet", "security_group", "ec2_instance", "rds_instance", "s3_bucket",
            "iam_role", "load_balancer", "lambda", "eks_cluster", "route_table", "nat_gateway"],
    "gcp": ["vpc", "subnet", "firewall", "compute_instance", "sql_instance", "storage_bucket",
            "service_account", "load_balancer", "cloud_function", "gke_cluster"],
    "azure": ["virtual_network", "subnet", "network_security_group", "vm", "sql_database",
              "storage_account", "managed_identity", "load_balancer", "function_app", "aks_cluster"],
}
REGION_POOL = ["us-east-1", "us-west-2", "eu-west-1", "ap-southeast-1", "ap-northeast-1"]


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
    edge_type: str  # explicit, implicit, sg_ref, data_source


@dataclass
class TrainingSample:
    graph_id: str
    nodes: list
    edges: list  # [[src_idx, tgt_idx, type_encoded]]
    changed_node_idx: int
    affected_node_indices: list
    disruption_probabilities: list


class InfraGraphGenerator:
    """Generates synthetic but realistic cloud infrastructure graphs."""

    def __init__(self, seed: int = 42):
        random.seed(seed)

    def generate(self, provider: str | None = None) -> tuple[list, list, list]:
        """Generate a single infrastructure graph. Returns (nodes, edges, graph_dict)."""
        provider = provider or random.choice(PROVIDERS)
        nodes: list[InfraNode] = []
        edges: list[InfraEdge] = []
        adj: dict[str, list[str]] = {}
        counter = [0]

        def nid(prefix: str) -> str:
            counter[0] += 1
            return f"{prefix}-{counter[0]:06d}"

        # 1. VPC (1-3 per graph)
        num_vpcs = random.randint(1, 3)
        vpcs = []
        for _ in range(num_vpcs):
            vpc = InfraNode(
                id=nid("vpc"), name="main-vpc", type="vpc", provider=provider,
                region=random.choice(REGION_POOL),
                attributes={"cidr_block": f"10.{random.randint(0, 255)}.0.0/16"},
            )
            nodes.append(vpc)
            vpcs.append(vpc)
            adj[vpc.id] = []

        # 2. Subnets (2-5 per VPC, multi-AZ)
        subnets = []
        for vpc in vpcs:
            num_subnets = random.randint(2, 5)
            for i in range(num_subnets):
                az = random.choice(["a", "b", "c"])
                subnet_cidr = f"10.{counter[0] % 256}.{i + 1}.0/24"
                subnet = InfraNode(
                    id=nid("subnet"), name=f"subnet-{i}", type="subnet", provider=provider,
                    region=vpc.region,
                    attributes={"cidr_block": subnet_cidr, "vpc_id": vpc.id, "az": az, "public": (i == 0)},
                )
                nodes.append(subnet)
                subnets.append(subnet)
                adj[subnet.id] = []
                edges.append(InfraEdge(subnet.id, vpc.id, "belongs_to", "explicit"))
                adj[subnet.id].append(vpc.id)
                adj[vpc.id].append(subnet.id)

        # 3. Security groups (1-3 per VPC)
        security_groups = []
        for vpc in vpcs:
            for sg_type in ["web", "app", "db"]:
                sg = InfraNode(
                    id=nid("sg"), name=f"{sg_type}-sg", type="security_group", provider=provider,
                    region=vpc.region,
                    attributes={"vpc_id": vpc.id, "name": f"{sg_type}-sg"},
                )
                nodes.append(sg)
                security_groups.append(sg)
                adj[sg.id] = []
                edges.append(InfraEdge(sg.id, vpc.id, "scopes", "explicit"))
                adj[sg.id].append(vpc.id)
                adj[vpc.id].append(sg.id)

        # 4. Compute resources (2-5 per VPC)
        compute_resources = []
        for vpc in vpcs:
            vpc_subnets = [s for s in subnets if s.attributes.get("vpc_id") == vpc.id]
            vpc_sgs = [s for s in security_groups if s.attributes.get("vpc_id") == vpc.id]
            for _ in range(random.randint(2, 5)):
                instance_type = random.choice(["t3.micro", "t3.small", "t3.medium", "m5.large"])
                subnet = random.choice(vpc_subnets) if vpc_subnets else None
                sg = random.choice(vpc_sgs) if vpc_sgs else None

                if provider == "aws":
                    rtype = "ec2_instance"
                elif provider == "gcp":
                    rtype = "compute_instance"
                else:
                    rtype = "vm"

                instance = InfraNode(
                    id=nid("i"), name=f"i-{len(compute_resources)}", type=rtype, provider=provider,
                    region=vpc.region,
                    attributes={"instance_type": instance_type, "vpc_id": vpc.id},
                )
                nodes.append(instance)
                compute_resources.append(instance)
                adj[instance.id] = []
                if subnet:
                    edges.append(InfraEdge(instance.id, subnet.id, "runs_in", "explicit"))
                    adj[instance.id].append(subnet.id)
                    adj[subnet.id].append(instance.id)
                if sg:
                    edges.append(InfraEdge(instance.id, sg.id, "protected_by", "sg_ref"))
                    adj[instance.id].append(sg.id)
                    adj[sg.id].append(instance.id)

        return nodes, edges, adj

    def _make_node(self, res_type: str, provider: str, region: str | None = None, **attrs) -> InfraNode:
        """Create a single infrastructure node."""
        type_prefix = {
            "vpc": "vpc", "subnet": "subnet", "security_group": "sg",
            "ec2_instance": "i", "compute_instance": "gce", "vm": "vm",
            "rds_instance": "db", "sql_instance": "cloudsql", "sql_database": "sqldb",
            "s3_bucket": "bucket", "storage_bucket": "gcs", "storage_account": "sa",
            "iam_role": "role", "service_account": "sa", "managed_identity": "mi",
            "load_balancer": "lb", "lambda": "fn", "cloud_function": "fn",
            "function_app": "fn", "eks_cluster": "eks", "gke_cluster": "gke",
            "aks_cluster": "aks", "firewall": "fw", "network_security_group": "nsg",
        }.get(res_type, "r")
        node_id = f"{type_prefix}-{random.randint(100000, 999999):06d}"
        region = region or random.choice(REGION_POOL)
        return InfraNode(
            id=node_id, name=node_id, type=res_type, provider=provider, region=region,
            attributes=attrs,
            tags={"Environment": random.choice(["prod", "staging", "dev"]),
                  "Owner": f"team-{random.randint(1, 5)}"},
            monthly_cost=round(random.uniform(5, 500), 2),
            drift_frequency=round(random.expovariate(5), 2),
            compliance_score=round(random.uniform(60, 100), 1),
        )


class TrainingSampleGenerator:
    """Generates training samples: (graph, change, affected_resources_with_probs)."""

    def __init__(self):
        self.graph_gen = InfraGraphGenerator()
        self.edge_type_map = {"explicit": 0, "implicit": 1, "sg_ref": 2, "data_source": 3}

    def generate_sample(self) -> TrainingSample:
        """Generate a single training sample: graph + change + ground truth."""
        nodes, edges, adj = self.graph_gen.generate()

        if len(nodes) < 3:
            return self.generate_sample()

        # Pick a random node to "change"
        changed_idx = random.randint(0, len(nodes) - 1)
        changed_node = nodes[changed_idx]

        # Compute ground truth: BFS downstream impact
        affected = self._compute_cascade(adj, changed_idx, max_hops=5)

        # Generate probabilities (decay with distance, modulated by type sensitivity)
        disruption_probs = []
        for aff_idx, distance in affected:
            base_prob = max(0.1, 0.95 ** distance)
            sensitivity = self._get_sensitivity(nodes[aff_idx].type)
            prob = min(1.0, base_prob * sensitivity)
            prob = max(0.0, min(1.0, prob + random.gauss(0, 0.05)))
            disruption_probs.append(prob)

        # Build edge index with type encoding
        node_id_to_idx = {n.id: i for i, n in enumerate(nodes)}
        edge_index = []
        for e in edges:
            si = node_id_to_idx.get(e.source)
            ti = node_id_to_idx.get(e.target)
            if si is not None and ti is not None:
                et = self.edge_type_map.get(e.edge_type, 0)
                edge_index.append([si, ti, et])

        return TrainingSample(
            graph_id=f"synth-{random.randint(100000, 999999)}",
            nodes=[asdict(n) for n in nodes],
            edges=edge_index,
            changed_node_idx=changed_idx,
            affected_node_indices=[idx for idx, _ in affected],
            disruption_probabilities=disruption_probs,
        )

    def _compute_cascade(self, adj: dict, start_idx: int, max_hops: int = 5) -> list:
        """BFS to find all downstream nodes."""
        all_ids = list(adj.keys())
        if start_idx >= len(all_ids):
            return []
        start_id = all_ids[start_idx]
        visited = {start_id: 0}
        queue = [(start_id, 0)]
        result = []
        while queue:
            current, dist = queue.pop(0)
            if dist > 0:
                if current in all_ids:
                    result.append((all_ids.index(current), dist))
            if dist >= max_hops:
                continue
            for succ in adj.get(current, []):
                if succ not in visited or visited[succ] > dist + 1:
                    visited[succ] = dist + 1
                    queue.append((succ, dist + 1))
        return result

    def _get_sensitivity(self, res_type: str) -> float:
        """How sensitive is this resource type to upstream changes?"""
        sensitivity_map = {
            "rds_instance": 1.5, "sql_instance": 1.5, "sql_database": 1.5,
            "eks_cluster": 1.4, "gke_cluster": 1.4, "aks_cluster": 1.4,
            "ec2_instance": 1.2, "compute_instance": 1.2, "vm": 1.2,
            "load_balancer": 1.1, "lambda": 1.3, "cloud_function": 1.3,
            "iam_role": 1.0, "service_account": 1.0, "managed_identity": 1.0,
            "vpc": 0.9, "subnet": 1.0, "security_group": 1.3,
        }
        return sensitivity_map.get(res_type, 1.0)


def main():
    parser = argparse.ArgumentParser(description="Generate synthetic infrastructure graphs for GNN training")
    parser.add_argument("--graphs", type=int, default=100)
    parser.add_argument("--output", type=str, default="/app/ml/synthetic_data")
    args = parser.parse_args()

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    gen = TrainingSampleGenerator()
    samples = [gen.generate_sample() for _ in range(args.graphs)]
    log.info(f"Generated {len(samples)} samples")

    output_file = output_dir / "training_data.json"
    with open(output_file, "w") as f:
        json.dump([asdict(s) for s in samples], f)
    log.info(f"Saved to {output_file}")


if __name__ == "__main__":
    main()

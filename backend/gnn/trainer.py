"""GNN model training - GAT architecture using PyTorch Geometric."""
from __future__ import annotations

import json
import logging
import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch_geometric.data import Data, DataLoader
from torch_geometric.nn import GATConv

logger = logging.getLogger(__name__)


@dataclass
class GNNConfig:
    num_node_features: int = 16
    num_edge_types: int = 4
    hidden_channels: int = 64
    num_layers: int = 3
    num_heads: int = 4
    dropout: float = 0.2
    learning_rate: float = 0.001
    batch_size: int = 32
    epochs: int = 100


class FeatureEncoder:
    def __init__(self):
        self.resource_type_vocab: dict[str, int] = {"<PAD>": 0, "<UNK>": 1}
        self.provider_vocab: dict[str, int] = {"aws": 2, "gcp": 3, "azure": 4}
        self._build_vocab()

    def _build_vocab(self):
        idx = 5
        for provider_types in [
            ["vpc", "subnet", "security_group", "ec2_instance", "rds_instance", "s3_bucket", "iam_role", "load_balancer", "lambda", "eks_cluster", "route_table", "nat_gateway", "firewall", "network_security_group", "vm", "sql_database", "storage_account", "managed_identity", "compute_instance", "sql_instance", "storage_bucket", "service_account", "cloud_function", "function_app", "aks_cluster", "gke_cluster", "virtual_network"],
        ]:
            for rt in provider_types:
                if rt not in self.resource_type_vocab:
                    self.resource_type_vocab[rt] = idx
                    idx += 1

    def encode_node(self, node: dict) -> torch.Tensor:
        features = []
        rt = node.get("type", "<UNK>")
        rt_idx = self.resource_type_vocab.get(rt, 1)
        rt_onehot = [0.0] * 30
        if rt_idx < 30:
            rt_onehot[rt_idx] = 1.0
        features.extend(rt_onehot)
        provider = node.get("provider", "aws")
        p_idx = self.provider_vocab.get(provider, 1)
        p_onehot = [0.0] * 5
        if p_idx < 5:
            p_onehot[p_idx] = 1.0
        features.extend(p_onehot)
        attrs = node.get("attributes", {}) or {}
        numeric = [
            float(node.get("monthly_cost", 0)) / 1000.0,
            float(node.get("drift_frequency", 0)),
            float(node.get("compliance_score", 100)) / 100.0,
            float(len(attrs)),
            float(attrs.get("public", False)) if isinstance(attrs, dict) else 0.0,
            float(attrs.get("encrypted", False)) if isinstance(attrs, dict) else 0.0,
            float(attrs.get("multi_az", False)) if isinstance(attrs, dict) else 0.0,
        ]
        features.extend(numeric)
        return torch.tensor(features, dtype=torch.float)


class BlastRadiusGAT(nn.Module):
    """Graph Attention Network for blast radius prediction."""

    def __init__(self, config: GNNConfig):
        super().__init__()
        self.config = config
        self.node_encoder = nn.Linear(config.num_node_features, config.hidden_channels)
        self.gat_layers = nn.ModuleList()
        for i in range(config.num_layers):
            self.gat_layers.append(GATConv(config.hidden_channels, config.hidden_channels // config.num_heads, heads=config.num_heads, dropout=config.dropout, edge_dim=config.num_edge_types))
        self.output_mlp = nn.Sequential(
            nn.Linear(config.hidden_channels, config.hidden_channels // 2),
            nn.ReLU(),
            nn.Dropout(config.dropout),
            nn.Linear(config.hidden_channels // 2, 1),
        )

    def forward(self, data: Data) -> torch.Tensor:
        x, edge_index, edge_attr, batch = data.x, data.edge_index, data.edge_attr, data.batch
        h = F.relu(self.node_encoder(x))
        for gat in self.gat_layers:
            h_new = F.elu(gat(h, edge_index, edge_attr=edge_attr))
            if h_new.shape == h.shape:
                h = h + h_new
            else:
                h = h_new
        out = self.output_mlp(h).squeeze(-1)
        return torch.sigmoid(out)

    def predict(self, data: Data) -> Any:
        self.eval()
        with torch.no_grad():
            return self.forward(data).cpu().numpy()


def sample_to_pyg(sample: dict, encoder: FeatureEncoder) -> Data:
    nodes = sample["nodes"]
    edges = sample.get("edges", [])
    x = torch.stack([encoder.encode_node(n) for n in nodes])
    if edges:
        edge_index = torch.tensor([[e[0] for e in edges], [e[1] for e in edges]], dtype=torch.long)
        edge_attr = torch.tensor([[1.0 if i == e[2] else 0.0 for i in range(4)] for e in edges], dtype=torch.float)
    else:
        edge_index = torch.zeros((2, 0), dtype=torch.long)
        edge_attr = torch.zeros((0, 4), dtype=torch.float)
    y = torch.zeros(len(nodes), dtype=torch.float)
    for aff_idx, prob in zip(sample["affected_node_indices"], sample["disruption_probabilities"]):
        if aff_idx < len(y):
            y[aff_idx] = prob
    return Data(x=x, edge_index=edge_index, edge_attr=edge_attr, y=y)


def live_graph_to_pyg(graph: dict, encoder: FeatureEncoder) -> Data:
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    x = torch.stack([encoder.encode_node(n) for n in nodes])
    if edges:
        edge_index = torch.tensor([[e["source_idx"] for e in edges], [e["target_idx"] for e in edges]], dtype=torch.long)
        edge_type_map = {"explicit": 0, "implicit": 1, "sg_ref": 2, "data_source": 3}
        attrs = []
        for e in edges:
            et = edge_type_map.get(e.get("edge_type", "explicit"), 0)
            attrs.append([1.0 if i == et else 0.0 for i in range(4)])
        edge_attr = torch.tensor(attrs, dtype=torch.float)
    else:
        edge_index = torch.zeros((2, 0), dtype=torch.long)
        edge_attr = torch.zeros((0, 4), dtype=torch.float)
    return Data(x=x, edge_index=edge_index, edge_attr=edge_attr)


def partition_graph(data: Data, threshold: int = 1000) -> list[Data]:
    if data.num_nodes <= threshold:
        return [data]
    import networkx as nx
    edge_index_np = data.edge_index.cpu().numpy()
    g = nx.Graph()
    g.add_nodes_from(range(data.num_nodes))
    for src, tgt in zip(edge_index_np[0], edge_index_np[1]):
        g.add_edge(int(src), int(tgt))
    components = list(nx.connected_components(g))
    partitions = []
    current: list[int] = []
    for component in components:
        if len(current) + len(component) > threshold:
            if current:
                partitions.append(_extract_subgraph(data, current))
            current = list(component)
        else:
            current.extend(component)
    if current:
        partitions.append(_extract_subgraph(data, current))
    return partitions


def _extract_subgraph(data: Data, node_indices: list[int]) -> Data:
    node_set = set(node_indices)
    node_map = {old: new for new, old in enumerate(node_indices)}
    new_src, new_tgt, new_attrs = [], [], []
    for i in range(data.edge_index.size(1)):
        src, tgt = int(data.edge_index[0, i]), int(data.edge_index[1, i])
        if src in node_set and tgt in node_set:
            new_src.append(node_map[src])
            new_tgt.append(node_map[tgt])
            if data.edge_attr is not None:
                new_attrs.append(data.edge_attr[i].tolist())
    return Data(
        x=data.x[node_indices],
        edge_index=torch.tensor([new_src, new_tgt], dtype=torch.long) if new_src else torch.zeros((2, 0), dtype=torch.long),
        edge_attr=torch.tensor(new_attrs, dtype=torch.float) if new_attrs else torch.zeros((0, 4), dtype=torch.float),
    )


def train(data_path: str, output_path: str, epochs: int = 50):
    """Train GNN model on generated data."""
    with open(data_path) as f:
        samples = json.load(f)
    encoder = FeatureEncoder()
    config = GNNConfig()
    sample_features = encoder.encode_node({"type": "vpc", "provider": "aws", "attributes": {}, "monthly_cost": 0, "drift_frequency": 0, "compliance_score": 100})
    config.num_node_features = sample_features.shape[0]
    data_list = [sample_to_pyg(s, encoder) for s in samples]
    split = int(0.8 * len(data_list))
    train_data, val_data = data_list[:split], data_list[split:]
    train_loader = DataLoader(train_data, batch_size=config.batch_size, shuffle=True)
    model = BlastRadiusGAT(config)
    optimizer = torch.optim.Adam(model.parameters(), lr=config.learning_rate)
    criterion = nn.BCELoss()
    for epoch in range(epochs):
        model.train()
        total_loss = 0
        for batch in train_loader:
            optimizer.zero_grad()
            pred = model(batch)
            loss = criterion(pred, batch.y)
            loss.backward()
            optimizer.step()
            total_loss += loss.item() * batch.num_graphs
        if (epoch + 1) % 10 == 0:
            avg = total_loss / len(train_data)
            logger.info(f"Epoch {epoch+1}/{epochs} | train_loss={avg:.4f}")
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    torch.save({"model_state_dict": model.state_dict(), "config": config.__dict__}, output_path)
    with open(Path(output_path).parent / "encoder.pkl", "wb") as f:
        pickle.dump(encoder, f)
    with open(Path(output_path).parent / "config.pkl", "wb") as f:
        pickle.dump(config, f)
    logger.info(f"Model saved to {output_path}")

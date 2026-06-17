"""
GNN Model - Graph Attention Network for blast radius prediction
Predicts per-node disruption probability using PyTorch Geometric.
"""
from __future__ import annotations

import json
import logging
import pickle
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Any

import networkx as nx
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch_geometric.data import Data
from torch_geometric.loader import DataLoader
from torch_geometric.nn import GATConv, SAGEConv
from torch_geometric.utils import from_networkx, to_dense_adj, to_undirected

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


# =============================================================
# Configuration
# =============================================================

@dataclass
class GNNConfig:
    """Hyperparameters for the GNN model."""
    # Model architecture
    num_node_features: int = 16
    num_edge_types: int = 4  # explicit, implicit, sg_ref, data_source
    hidden_channels: int = 64
    num_layers: int = 3
    num_heads: int = 4
    dropout: float = 0.2
    # Training
    learning_rate: float = 0.001
    batch_size: int = 32
    epochs: int = 100
    # Inference
    partition_threshold: int = 1000


# =============================================================
# Feature Encoder
# =============================================================

class FeatureEncoder:
    """Encode nodes into fixed-size feature vectors for the GNN."""

    def __init__(self):
        self.resource_type_vocab: dict[str, int] = {"<PAD>": 0, "<UNK>": 1}
        self.provider_vocab: dict[str, int] = {"aws": 2, "gcp": 3, "azure": 4}
        self._build_vocab()

    def _build_vocab(self):
        """Build vocabulary of resource types → integer IDs."""
        idx = 5
        all_types = [
            "vpc", "subnet", "security_group", "ec2_instance", "rds_instance",
            "s3_bucket", "iam_role", "load_balancer", "lambda", "eks_cluster",
            "route_table", "nat_gateway", "firewall", "network_security_group",
            "vm", "sql_database", "storage_account", "managed_identity",
            "compute_instance", "sql_instance", "storage_bucket",
            "service_account", "cloud_function", "function_app",
            "aks_cluster", "gke_cluster", "virtual_network",
        ]
        for rt in all_types:
            if rt not in self.resource_type_vocab:
                self.resource_type_vocab[rt] = idx
                idx += 1

    def encode_node(self, node: dict) -> torch.Tensor:
        """Encode a single node to a fixed-size feature vector."""
        features = []

        # Resource type one-hot (truncated to 30 dims)
        rt = node.get("type", "<UNK>")
        rt_idx = self.resource_type_vocab.get(rt, 1)  # UNK
        rt_onehot = np.zeros(30, dtype=np.float32)
        if rt_idx < 30:
            rt_onehot[rt_idx] = 1.0
        features.append(rt_onehot)

        # Provider one-hot (5 dims)
        provider = node.get("provider", "aws")
        p_idx = self.provider_vocab.get(provider, 1)
        p_onehot = np.zeros(5, dtype=np.float32)
        if p_idx < 5:
            p_onehot[p_idx] = 1.0
        features.append(p_onehot)

        # Numeric features (7 dims)
        attrs = node.get("attributes", {}) or {}
        numeric = [
            float(node.get("monthly_cost", 0) or 0) / 1000.0,  # Normalized
            float(node.get("drift_frequency", 0) or 0),
            float(node.get("compliance_score", 100) or 100) / 100.0,
            float(len(attrs)),
            float(attrs.get("public", False)) if isinstance(attrs, dict) else 0.0,
            float(attrs.get("encrypted", False)) if isinstance(attrs, dict) else 0.0,
            float(attrs.get("multi_az", False)) if isinstance(attrs, dict) else 0.0,
        ]
        features.append(np.array(numeric, dtype=np.float32))

        return torch.tensor(np.concatenate(features), dtype=torch.float)

    def encode_edge(self, edge_type: int) -> torch.Tensor:
        """Encode edge type as one-hot vector."""
        onehot = np.zeros(4, dtype=np.float32)
        if 0 <= edge_type < 4:
            onehot[edge_type] = 1.0
        return torch.tensor(onehot, dtype=torch.float)


# =============================================================
# Model Architecture: Graph Attention Network
# =============================================================

class BlastRadiusGAT(nn.Module):
    """Graph Attention Network for blast radius prediction.

    Architecture:
        - Input projection: node features → hidden_dim
        - N x GATConv layers with multi-head attention
        - Edge-type conditioning via edge_attr
        - Per-node binary classification: disrupted or not
        - Sigmoid output for probability [0, 1]
    """

    def __init__(self, config: GNNConfig):
        super().__init__()
        self.config = config

        # Node feature projection
        self.node_encoder = nn.Linear(config.num_node_features, config.hidden_channels)

        # GAT layers (multi-head attention)
        self.gat_layers = nn.ModuleList()
        for _ in range(config.num_layers):
            self.gat_layers.append(
                GATConv(
                    config.hidden_channels,
                    config.hidden_channels // config.num_heads,
                    heads=config.num_heads,
                    dropout=config.dropout,
                    edge_dim=config.num_edge_types,
                )
            )

        # Output layer: per-node disruption probability
        self.output_mlp = nn.Sequential(
            nn.Linear(config.hidden_channels, config.hidden_channels // 2),
            nn.ReLU(),
            nn.Dropout(config.dropout),
            nn.Linear(config.hidden_channels // 2, 1),
        )

    def forward(self, data: Data) -> torch.Tensor:
        """Forward pass: returns per-node disruption probabilities."""
        x, edge_index, edge_attr = data.x, data.edge_index, data.edge_attr

        # Encode nodes
        h = F.relu(self.node_encoder(x))

        # Apply GAT layers with residual connections
        for gat in self.gat_layers:
            h_new = F.elu(gat(h, edge_index, edge_attr=edge_attr))
            if h_new.shape == h.shape:
                h = h + h_new  # Residual connection
            else:
                h = h_new

        # Per-node output (sigmoid for probability)
        out = self.output_mlp(h).squeeze(-1)
        return torch.sigmoid(out)

    def predict(self, data: Data) -> np.ndarray:
        """Inference: returns numpy array of probabilities."""
        self.eval()
        with torch.no_grad():
            probs = self.forward(data)
        return probs.cpu().numpy()


# =============================================================
# Data Conversion Utilities
# =============================================================

def sample_to_pyg(sample: dict, encoder: FeatureEncoder) -> Data:
    """Convert a training sample dict to PyTorch Geometric Data object."""
    nodes = sample["nodes"]
    edges = sample.get("edges", [])

    # Encode node features
    x = torch.stack([encoder.encode_node(n) for n in nodes])

    # Build edge_index and edge_attr
    if edges:
        edge_index = torch.tensor(
            [[e[0] for e in edges], [e[1] for e in edges]], dtype=torch.long
        )
        edge_attr = torch.tensor(
            [[1.0 if i == e[2] else 0.0 for i in range(4)] for e in edges], dtype=torch.float
        )
    else:
        edge_index = torch.zeros((2, 0), dtype=torch.long)
        edge_attr = torch.zeros((0, 4), dtype=torch.float)

    # Build target: per-node disruption probability
    y = torch.zeros(len(nodes), dtype=torch.float)
    for aff_idx, prob in zip(sample.get("affected_node_indices", []), sample.get("disruption_probabilities", [])):
        if aff_idx < len(y):
            y[aff_idx] = prob

    return Data(x=x, edge_index=edge_index, edge_attr=edge_attr, y=y)


def live_graph_to_pyg(graph_json: dict, encoder: FeatureEncoder) -> Data:
    """Convert a live infrastructure graph (from API) to PyG Data."""
    nodes = graph_json.get("nodes", [])
    edges = graph_json.get("edges", [])

    x = torch.stack([encoder.encode_node(n) for n in nodes])

    if edges:
        edge_index = torch.tensor(
            [[e["source_idx"] for e in edges], [e["target_idx"] for e in edges]], dtype=torch.long
        )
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


# =============================================================
# Graph Partitioning (for 5000+ nodes)
# =============================================================

def partition_graph(data: Data, threshold: int = 1000) -> list[Data]:
    """Partition a large graph into subgraphs for efficient inference.

    Strategy: connected components + size-balanced splitting.
    """
    if data.num_nodes <= threshold:
        return [data]

    log.info(f"Partitioning graph with {data.num_nodes} nodes (threshold: {threshold})")

    edge_index_np = data.edge_index.cpu().numpy()
    g = nx.Graph()
    g.add_nodes_from(range(data.num_nodes))
    for src, tgt in zip(edge_index_np[0], edge_index_np[1]):
        g.add_edge(int(src), int(tgt))

    components = list(nx.connected_components(g))
    log.info(f"Found {len(components)} connected components")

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

    log.info(f"Created {len(partitions)} partitions")
    return partitions


def _extract_subgraph(data: Data, node_indices: list[int]) -> Data:
    """Extract a subgraph containing only the specified nodes."""
    node_set = set(node_indices)
    node_map = {old_idx: new_idx for new_idx, old_idx in enumerate(node_indices)}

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


# =============================================================
# Training
# =============================================================

def train_model(data_path: str, output_path: str = "/app/checkpoints/gnn_v1.pt", epochs: int = 50) -> None:
    """Train the GNN model on generated data."""
    log.info(f"Loading training data from {data_path}")
    with open(data_path) as f:
        samples = json.load(f)
    log.info(f"Loaded {len(samples)} training samples")

    encoder = FeatureEncoder()
    config = GNNConfig()

    # Determine input feature dimension
    sample_features = encoder.encode_node({
        "type": "vpc", "provider": "aws", "attributes": {},
        "monthly_cost": 0, "drift_frequency": 0, "compliance_score": 100
    })
    config.num_node_features = sample_features.shape[0]

    # Convert to PyG format
    log.info("Converting to PyTorch Geometric format...")
    data_list = [sample_to_pyg(s, encoder) for s in samples]

    # Train/val split
    split = int(0.8 * len(data_list))
    train_data, val_data = data_list[:split], data_list[split:]

    # Build model
    model = BlastRadiusGAT(config)
    optimizer = torch.optim.Adam(model.parameters(), lr=config.learning_rate)
    criterion = nn.BCELoss()

    train_loader = DataLoader(train_data, batch_size=config.batch_size, shuffle=True)

    log.info(f"Training for {epochs} epochs on {len(train_data)} graphs")
    for epoch in range(epochs):
        model.train()
        total_loss = 0.0
        for batch in train_loader:
            optimizer.zero_grad()
            pred = model(batch)
            loss = criterion(pred, batch.y)
            loss.backward()
            optimizer.step()
            total_loss += loss.item() * batch.num_graphs

        avg_loss = total_loss / len(train_data) if train_data else 0.0
        if (epoch + 1) % 10 == 0 or epoch == 0:
            log.info(f"Epoch {epoch + 1}/{epochs} | train_loss={avg_loss:.4f}")

    # Save
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    torch.save({
        "model_state_dict": model.state_dict(),
        "config": config.__dict__,
    }, output_path)
    with open(Path(output_path).parent / "encoder.pkl", "wb") as f:
        pickle.dump(encoder, f)
    with open(Path(output_path).parent / "config.pkl", "wb") as f:
        pickle.dump(config, f)
    log.info(f"✓ Model saved to {output_path}")


# =============================================================
# CLI Entry Point
# =============================================================

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/app/ml/synthetic_data/training_data.json")
    parser.add_argument("--output", default="/app/checkpoints/gnn_v1.pt")
    parser.add_argument("--epochs", type=int, default=50)
    args = parser.parse_args()
    train_model(args.data, args.output, args.epochs)

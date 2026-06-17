"""GNN inference helper for the blast radius service."""
from __future__ import annotations

import logging
import pickle
from pathlib import Path

import numpy as np
import torch

from gnn.trainer import BlastRadiusGAT, FeatureEncoder, GNNConfig, live_graph_to_pyg, partition_graph

logger = logging.getLogger(__name__)


class BlastRadiusPredictor:
    def __init__(self, model_path: str, encoder: FeatureEncoder, config: GNNConfig, device: str = "cpu"):
        self.device = device
        self.encoder = encoder
        self.config = config
        if Path(model_path).exists():
            checkpoint = torch.load(model_path, map_location=device, weights_only=False)
            if isinstance(checkpoint.get("config"), dict):
                for k, v in checkpoint["config"].items():
                    setattr(config, k, v)
            sample_features = encoder.encode_node({"type": "vpc", "provider": "aws", "attributes": {}, "monthly_cost": 0, "drift_frequency": 0, "compliance_score": 100})
            config.num_node_features = sample_features.shape[0]
            self.model = BlastRadiusGAT(config).to(device)
            self.model.load_state_dict(checkpoint["model_state_dict"])
            self.model.eval()
        else:
            logger.warning(f"Model not found at {model_path}, using random init")
            config.num_node_features = 30
            self.model = BlastRadiusGAT(config).to(device)

    def predict(self, graph, threshold: float = 0.3) -> list[dict]:
        partitions = partition_graph(graph, threshold=self.config.partition_threshold)
        all_probs = np.zeros(graph.num_nodes, dtype=np.float32)
        node_offset = 0
        for partition in partitions:
            partition = partition.to(self.device)
            probs = self.model.predict(partition)
            for i, p in enumerate(probs):
                if node_offset + i < graph.num_nodes:
                    all_probs[node_offset + i] = p
            node_offset += partition.num_nodes
        results = []
        for idx, prob in enumerate(all_probs):
            if prob > threshold:
                results.append({
                    "node_idx": int(idx),
                    "probability": float(prob),
                    "severity": self._severity(prob),
                })
        results.sort(key=lambda x: x["probability"], reverse=True)
        return results

    def _severity(self, prob: float) -> str:
        if prob > 0.7: return "critical"
        if prob > 0.5: return "high"
        if prob > 0.3: return "medium"
        return "low"

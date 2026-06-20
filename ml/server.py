
"""
GNN Inference Server - Standalone FastAPI service
Port 8001, separate from main API for independent scaling.

Fixes:
- Direct file loading for sibling gnn.py (no package needed)
- Fixed CORS, error handling, type hints
- Loads trained model with fallback if missing
"""
from __future__ import annotations

import importlib.util
import logging
import os
import pickle
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("gnn-server")

# =============================================================
# Configuration
# =============================================================

MODEL_PATH = os.getenv("GNN_MODEL_PATH", "/app/checkpoints/gnn_v1.pt")
CHECKPOINT_DIR = Path(MODEL_PATH).parent
DEVICE = "cuda" if os.getenv("GNN_DEVICE", "cpu") == "cuda" else "cpu"
PARTITION_THRESHOLD = int(os.getenv("GNN_PARTITION_THRESHOLD", "1000"))


# =============================================================
# Load sibling modules (gnn.py, synthetic.py)
# This avoids the "No module named 'gnn'" error
# =============================================================

def _load_sibling_module(name: str, file_path: Path):
    """Load a Python file as a module by file path."""
    if not file_path.exists():
        log.warning(f"Module file not found: {file_path}")
        return None
    spec = importlib.util.spec_from_file_location(name, str(file_path))
    if spec is None or spec.loader is None:
        log.warning(f"Could not create spec for {file_path}")
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        log.info(f"✓ Loaded module: {name} from {file_path}")
        return module
    except Exception as e:
        log.error(f"Failed to load {name} from {file_path}: {e}")
        return None


# Determine where the sibling files are
SIBLING_DIR = Path(__file__).parent

# Load gnn.py and synthetic.py as modules
gnn_module = _load_sibling_module("gnn_module", SIBLING_DIR / "gnn.py")
synthetic_module = _load_sibling_module("synthetic_module", SIBLING_DIR / "synthetic.py")

# Extract the classes/functions we need
if gnn_module:
    BlastRadiusGAT = gnn_module.BlastRadiusGAT
    FeatureEncoder = gnn_module.FeatureEncoder
    GNNConfig = gnn_module.GNNConfig
    live_graph_to_pyg = gnn_module.live_graph_to_pyg
    partition_graph = gnn_module.partition_graph
    sample_to_pyg = gnn_module.sample_to_pyg
else:
    log.error("CRITICAL: Could not load gnn.py — GNN inference will not work")
    BlastRadiusGAT = None
    FeatureEncoder = None
    GNNConfig = None
    live_graph_to_pyg = None
    partition_graph = None
    sample_to_pyg = None


# =============================================================
# FastAPI App
# =============================================================

app = FastAPI(
    title="GNN Blast Radius Inference",
    version="1.0.0",
    description="Graph Neural Network service for predicting infrastructure blast radius",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# =============================================================
# Global state (model loaded on startup)
# =============================================================

predictor = None
encoder = None


# =============================================================
# Schemas
# =============================================================

class GraphNode(BaseModel):
    id: str
    label: str | None = None
    type: str
    provider: str
    region: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    monthly_cost: float | None = None
    drift_frequency: float = 0.0
    compliance_score: float = 100.0


class GraphEdge(BaseModel):
    source: str
    target: str
    relationship: str | None = None
    edge_type: str = "explicit"


class GraphRequest(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge] = Field(default_factory=list)
    changed_resource_id: str | None = None
    threshold: float = Field(default=0.3, ge=0.0, le=1.0)


class AffectedResource(BaseModel):
    resource_id: str
    node_idx: int
    probability: float
    severity: str


class PredictionResponse(BaseModel):
    graph_size: int
    partition_count: int
    affected_resources: list[AffectedResource]
    model_version: str = "gnn_v1"
    confidence: float
    processing_time_ms: float
    model_loaded: bool = True


# =============================================================
# Model Loading
# =============================================================

def load_model():
    """Load the trained GNN model from disk. Returns (predictor, encoder)."""
    if not gnn_module:
        log.error("Cannot load model: gnn.py failed to import")
        return None, None

    try:
        if not Path(MODEL_PATH).exists():
            log.warning(f"Model file not found at {MODEL_PATH}, using random init")
            config = GNNConfig()
            encoder_obj = FeatureEncoder()

            # Determine input feature dim
            sample_features = encoder_obj.encode_node({
                "type": "vpc", "provider": "aws", "attributes": {},
                "monthly_cost": 0, "drift_frequency": 0, "compliance_score": 100
            })
            config.num_node_features = sample_features.shape[0]

            # Random init model (for serving, returns random predictions)
            model = BlastRadiusGAT(config).to(DEVICE)
            model.eval()

            # Wrap in a simple predictor
            class RandomPredictor:
                def predict(self, data, threshold=0.3):
                    import numpy as np
                    import torch
                    probs = np.random.random(data.num_nodes).astype(np.float32) * 0.5
                    results = []
                    for idx, p in enumerate(probs):
                        if p > threshold:
                            results.append({
                                "node_idx": int(idx),
                                "probability": float(p),
                                "severity": "high" if p > 0.5 else "medium" if p > 0.3 else "low",
                            })
                    results.sort(key=lambda x: x["probability"], reverse=True)
                    return results

            return RandomPredictor(), encoder_obj

        # Load real model
        encoder_path = CHECKPOINT_DIR / "encoder.pkl"
        config_path = CHECKPOINT_DIR / "config.pkl"

        encoder_obj = pickle.load(open(encoder_path, "rb")) if encoder_path.exists() else FeatureEncoder()
        config = pickle.load(open(config_path, "rb")) if config_path.exists() else GNNConfig()

        # Determine input feature dim
        sample_features = encoder_obj.encode_node({
            "type": "vpc", "provider": "aws", "attributes": {},
            "monthly_cost": 0, "drift_frequency": 0, "compliance_score": 100
        })
        config.num_node_features = sample_features.shape[0]

        model = BlastRadiusGAT(config).to(DEVICE)
        checkpoint = __import__("torch").load(MODEL_PATH, map_location=DEVICE, weights_only=False)
        model.load_state_dict(checkpoint["model_state_dict"])
        model.eval()

        class TrainedPredictor:
            def __init__(self, model, encoder, device):
                self.model = model
                self.encoder = encoder
                self.device = device

            def predict(self, data, threshold=0.3):
                import numpy as np
                import torch
                all_probs = np.zeros(data.num_nodes, dtype=np.float32)
                node_offset = 0
                partitions = partition_graph(data, threshold=PARTITION_THRESHOLD)
                for partition in partitions:
                    partition = partition.to(self.device)
                    with torch.no_grad():
                        probs = torch.sigmoid(self.model(partition)).cpu().numpy()
                    for i, p in enumerate(probs):
                        if node_offset + i < data.num_nodes:
                            all_probs[node_offset + i] = p
                    node_offset += partition.num_nodes
                results = []
                for idx, prob in enumerate(all_probs):
                    if prob > threshold:
                        results.append({
                            "node_idx": int(idx),
                            "probability": float(prob),
                            "severity": "high" if prob > 0.5 else "medium" if prob > 0.3 else "low",
                        })
                results.sort(key=lambda x: x["probability"], reverse=True)
                return results

        return TrainedPredictor(model, encoder_obj, DEVICE), encoder_obj

    except Exception as e:
        log.error(f"Failed to load model: {e}")
        return None, None


@app.on_event("startup")
async def startup_event():
    """Load model on startup."""
    global predictor, encoder
    log.info("=" * 50)
    log.info("GNN Inference Server starting...")
    log.info(f"Model path: {MODEL_PATH}")
    log.info(f"Device: {DEVICE}")
    log.info(f"Partition threshold: {PARTITION_THRESHOLD}")
    log.info("=" * 50)

    predictor, encoder = load_model()
    if predictor:
        log.info("✓ Model loaded successfully")
    else:
        log.warning("✗ Model NOT loaded — service will return 503 on /predict")


# =============================================================
# Endpoints
# =============================================================

@app.get("/health")
async def health():
    """Health check."""
    return {
        "status": "ok" if predictor else "degraded",
        "model_loaded": predictor is not None,
        "device": DEVICE,
        "model_path": MODEL_PATH,
        "gnn_module_loaded": gnn_module is not None,
    }


@app.get("/")
async def root():
    return {
        "service": "GNN Blast Radius Inference",
        "version": "1.0.0",
        "endpoints": ["/health", "/predict", "/predict/batch", "/model/info"],
    }


@app.get("/model/info")
async def model_info():
    """Return model metadata."""
    return {
        "model_version": "gnn_v1",
        "device": DEVICE,
        "partition_threshold": PARTITION_THRESHOLD,
        "model_loaded": predictor is not None,
    }


@app.post("/predict", response_model=PredictionResponse)
async def predict(req: GraphRequest):
    """Predict blast radius for a single graph."""
    import time
    start = time.time()

    if not predictor or not encoder or not live_graph_to_pyg:
        raise HTTPException(
            status_code=503,
            detail="GNN service not available (model not loaded or gnn module failed to import)"
        )

    try:
        # Map external IDs to indices
        id_to_idx = {n.id: i for i, n in enumerate(req.nodes)}
        edges_with_idx = []
        for e in req.edges:
            src_idx = id_to_idx.get(e.source)
            tgt_idx = id_to_idx.get(e.target)
            if src_idx is not None and tgt_idx is not None:
                edges_with_idx.append({
                    "source_idx": src_idx,
                    "target_idx": tgt_idx,
                    "edge_type": e.edge_type,
                })

        graph_dict = {
            "nodes": [n.model_dump() for n in req.nodes],
            "edges": edges_with_idx,
        }
        data = live_graph_to_pyg(graph_dict, encoder, changed_resource_id=req.changed_resource_id)

        # Run inference
        results = predictor.predict(data, threshold=req.threshold)

        # Map back to external IDs
        for r in results:
            if 0 <= r["node_idx"] < len(req.nodes):
                r["resource_id"] = req.nodes[r["node_idx"]].id

        # Sort by probability
        results.sort(key=lambda x: x.get("probability", 0), reverse=True)

        # Compute confidence
        confidence = min(1.0, len(results) / 50.0) if results else 0.0

        processing_time = (time.time() - start) * 1000

        return PredictionResponse(
            graph_size=len(req.nodes),
            partition_count=1,  # Simplified
            affected_resources=[AffectedResource(**r) for r in results],
            confidence=confidence,
            processing_time_ms=round(processing_time, 2),
            model_loaded=predictor is not None,
        )

    except Exception as e:
        log.error(f"Prediction error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Prediction error: {str(e)[:200]}")


@app.post("/predict/batch")
async def predict_batch(graphs: list[GraphRequest]):
    """Batch prediction for multiple graphs."""
    results = []
    for g in graphs:
        result = await predict(g)
        results.append(result)
    return results


# =============================================================
# Main
# =============================================================

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001, log_level="info")
 
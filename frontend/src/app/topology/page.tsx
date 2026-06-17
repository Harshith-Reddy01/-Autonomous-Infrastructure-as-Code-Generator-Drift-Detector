"use client";

import { useEffect, useRef, useState, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import cytoscape from "cytoscape";
import fcose from "cytoscape-fcose";
import { Cloud, RefreshCw, X } from "lucide-react";
import { api } from "@/lib";

cytoscape.use(fcose);

export default function Topology() {
  const ref = useRef<HTMLDivElement>(null);
  const cyRef = useRef<any>(null);
  const [selected, setSelected] = useState<any>(null);

  // NEW: overlay state (Point 4)
  const [overlay, setOverlay] = useState<"none" | "blast" | "compliance">("none");
  const [blastData, setBlastData] = useState<any>(null);
  const [complianceFindings, setComplianceFindings] = useState<any[]>([]);

  // Fetch topology
  const { data, isLoading, refetch } = useQuery({
    queryKey: ["topology"],
    queryFn: () => api.get("/api/v1/infrastructure/topology").then((r) => r.data),
    refetchInterval: 60000,
  });

  // NEW: Load blast data when overlay toggled to "blast"
  useEffect(() => {
    if (overlay === "blast" && !blastData) {
      api
        .post("/api/v1/analysis/blast-radius", {
          plan_json: { resource_changes: [], plan_id: "preview" },
          include_cost: false,
        })
        .then((r) => setBlastData(r.data))
        .catch(() => setBlastData({ affected_resources: [] }));
    }
  }, [overlay, blastData]);

  // NEW: Load compliance findings when overlay toggled to "compliance"
  useEffect(() => {
    if (overlay === "compliance" && complianceFindings.length === 0) {
      api
        .get("/api/v1/compliance/findings?status=fail&limit=100")
        .then((r) => setComplianceFindings(r.data))
        .catch(() => setComplianceFindings([]));
    }
  }, [overlay, complianceFindings.length]);

  // NEW: Build highlight map (which nodes get overlay classes)
  const highlightMap = useMemo(() => {
    const map: Record<string, { type: string; severity?: string }> = {};

    if (overlay === "blast" && blastData?.affected_resources) {
      blastData.affected_resources.forEach((r: any) => {
        map[r.resource_id] = {
          type: r.distance === 1 ? "blast-direct" : "blast-transitive",
          severity: r.severity,
        };
      });
    }

    if (overlay === "compliance" && complianceFindings.length > 0) {
      complianceFindings.forEach((f: any) => {
        if (f.resource_id) {
          map[f.resource_id] = {
            type: f.severity === "critical" ? "compliance-critical" : "compliance-violation",
            severity: f.severity,
          };
        }
      });
    }

    return map;
  }, [overlay, blastData, complianceFindings]);

  // NEW: Build Cytoscape elements with overlay classes applied
  const elements = useMemo(() => {
    if (!data) return [];
    return [
      ...data.nodes.map((n: any) => {
        const hl = highlightMap[n.id];
        return {
          data: { id: n.id, label: n.label, ...n },
          classes: [
            `drift-${n.drift_status}`,
            `type-${n.type}`,
            `provider-${n.provider}`,
            hl ? `overlay-${hl.type}` : null,
          ]
            .filter(Boolean)
            .join(" "),
        };
      }),
      ...data.edges.map((e: any, i: number) => ({
        data: { id: `e${i}`, source: e.source, target: e.target, label: e.relationship },
        classes: `edge-${e.edge_type}`,
      })),
    ];
  }, [data, highlightMap]);

  // MODIFIED: Cytoscape effect now depends on elements (re-renders on overlay change)
  useEffect(() => {
    if (!data || !ref.current) return;
    if (cyRef.current) cyRef.current.destroy();
    cyRef.current = cytoscape({
      container: ref.current,
      elements,
      style: [
        // Base node style
        {
          selector: "node",
          style: {
            "background-color": "#64748b",
            "border-width": 2,
            "border-color": "#1e293b",
            label: "data(label)",
            "font-size": "10px",
            color: "#cbd5e1",
            "text-outline-color": "#0f172a",
            "text-outline-width": 2,
            "text-valign": "bottom",
            "text-halign": "center",
            width: 30,
            height: 30,
          },
        },
        // Drift status colors
        { selector: ".drift-in_sync", style: { "background-color": "#10b981" } },
        { selector: ".drift-cosmetic", style: { "background-color": "#f59e0b" } },
        { selector: ".drift-functional", style: { "background-color": "#f97316" } },
        {
          selector: ".drift-security",
          style: { "background-color": "#ef4444", "border-color": "#fca5a5", "border-width": 4 },
        },
        // Provider shapes
        { selector: ".provider-aws", style: { shape: "round-rectangle" } },
        { selector: ".provider-gcp", style: { shape: "ellipse" } },
        { selector: ".provider-azure", style: { shape: "diamond" } },
        // NEW: Blast radius overlay (Point 4)
        {
          selector: ".overlay-blast-direct",
          style: {
            "border-color": "#ef4444",
            "border-width": 6,
            "border-opacity": 0.9,
            "background-blacken": -0.3,
          },
        },
        {
          selector: ".overlay-blast-transitive",
          style: {
            "border-color": "#f97316",
            "border-width": 4,
            "border-opacity": 0.7,
          },
        },
        // NEW: Compliance overlay (Point 4)
        {
          selector: ".overlay-compliance-violation",
          style: {
            "background-color": "#fbbf24",
            "border-color": "#92400e",
            "border-width": 3,
          },
        },
        {
          selector: ".overlay-compliance-critical",
          style: {
            "background-color": "#dc2626",
            "border-color": "#7f1d1d",
            "border-width": 5,
          },
        },
        // Edge style
        {
          selector: "edge",
          style: {
            width: 1.5,
            "line-color": "#475569",
            "curve-style": "bezier",
            "target-arrow-shape": "triangle",
            "target-arrow-color": "#475569",
            opacity: 0.5,
          },
        },
      ],
      layout: {
        name: "fcose",
        quality: "default",
        randomize: true,
        animate: false,
        nodeSeparation: 100,
      } as any,
      minZoom: 0.1,
      maxZoom: 3,
      wheelSensitivity: 0.2,
    });
    cyRef.current.on("tap", "node", (evt: any) => setSelected(evt.target.data()));
    cyRef.current.on("tap", (evt: any) => {
      if (evt.target === cyRef.current) setSelected(null);
    });
    return () => {
      cyRef.current?.destroy();
    };
  }, [data, elements]);

  return (
    <div className="space-y-4 h-full flex flex-col">
      {/* Header with overlay toggle */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-3xl font-bold">Infrastructure Topology</h1>
          <p className="text-slate-400 mt-1">
            {data?.summary?.total_resources?.toLocaleString() || 0} resources ·{" "}
            {data?.summary?.total_relationships || 0} relationships
          </p>
        </div>
        <div className="flex gap-2">
          {/* NEW: Overlay toggle buttons (Point 4) */}
          <div className="bg-slate-800 rounded-lg p-1 flex">
            {(["none", "blast", "compliance"] as const).map((o) => (
              <button
                key={o}
                onClick={() => setOverlay(o)}
                className={`px-3 py-1 text-sm rounded transition ${
                  overlay === o
                    ? "bg-blue-600 text-white"
                    : "text-slate-300 hover:bg-slate-700"
                }`}
              >
                {o === "none" ? "No overlay" : o === "blast" ? "Blast Radius" : "Compliance"}
              </button>
            ))}
          </div>
          <button
            onClick={() => refetch()}
            className="flex items-center gap-2 px-4 py-2 bg-slate-800 hover:bg-slate-700 rounded-lg"
          >
            <RefreshCw className="w-4 h-4" /> Refresh
          </button>
        </div>
      </div>

      {/* NEW: Overlay legend (only shows when overlay active) */}
      {overlay !== "none" && (
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-3 flex items-center gap-6 text-xs">
          <div className="font-semibold text-slate-300">Legend:</div>
          {overlay === "blast" && (
            <>
              <div className="flex items-center gap-2">
                <div
                  className="w-4 h-4 rounded"
                  style={{ borderWidth: "6px", borderStyle: "solid", borderColor: "#ef4444", backgroundColor: "#1e293b" }}
                />
                <span className="text-slate-300">Direct impact (hop 1)</span>
              </div>
              <div className="flex items-center gap-2">
                <div
                  className="w-4 h-4 rounded"
                  style={{ borderWidth: "4px", borderStyle: "solid", borderColor: "#f97316", backgroundColor: "#1e293b" }}
                />
                <span className="text-slate-300">Transitive impact (hop 2+)</span>
              </div>
            </>
          )}
          {overlay === "compliance" && (
            <>
              <div className="flex items-center gap-2">
                <div className="w-4 h-4 rounded" style={{ backgroundColor: "#fbbf24" }} />
                <span className="text-slate-300">Violation</span>
              </div>
              <div className="flex items-center gap-2">
                <div className="w-4 h-4 rounded" style={{ backgroundColor: "#dc2626" }} />
                <span className="text-slate-300">Critical violation</span>
              </div>
            </>
          )}
        </div>
      )}

      {/* Main content: graph + detail panel */}
      <div className="flex-1 grid grid-cols-1 lg:grid-cols-4 gap-4 min-h-0">
        {/* Graph container */}
        <div
          className="lg:col-span-3 bg-slate-900 border border-slate-800 rounded-lg overflow-hidden relative"
          style={{ minHeight: 500 }}
        >
          {isLoading ? (
            <div className="absolute inset-0 flex items-center justify-center text-slate-500">
              Loading topology...
            </div>
          ) : (
            <div ref={ref} className="w-full h-full" />
          )}
          {/* Drift legend (always visible) */}
          <div className="absolute bottom-4 left-4 bg-slate-900/90 backdrop-blur border border-slate-700 rounded-lg p-3 text-xs space-y-1">
            <div className="font-semibold text-slate-300 mb-2">Drift Status</div>
            <div className="flex items-center gap-2">
              <div className="w-3 h-3 rounded-full" style={{ backgroundColor: "#10b981" }} />
              <span className="text-slate-300">in-sync</span>
            </div>
            <div className="flex items-center gap-2">
              <div className="w-3 h-3 rounded-full" style={{ backgroundColor: "#f59e0b" }} />
              <span className="text-slate-300">cosmetic</span>
            </div>
            <div className="flex items-center gap-2">
              <div className="w-3 h-3 rounded-full" style={{ backgroundColor: "#f97316" }} />
              <span className="text-slate-300">functional</span>
            </div>
            <div className="flex items-center gap-2">
              <div className="w-3 h-3 rounded-full" style={{ backgroundColor: "#ef4444" }} />
              <span className="text-slate-300">security</span>
            </div>
          </div>
        </div>

        {/* Detail panel */}
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-4 overflow-y-auto">
          {selected ? (
            <div className="space-y-3">
              <div className="flex items-start justify-between">
                <h3 className="font-semibold text-lg">{selected.label}</h3>
                <button
                  onClick={() => setSelected(null)}
                  className="text-slate-500 hover:text-slate-300"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
              <div className="space-y-2 text-sm">
                <div className="flex justify-between gap-2">
                  <span className="text-slate-400">Type</span>
                  <span className="text-slate-200 text-right">{selected.type}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="text-slate-400">Provider</span>
                  <span className="text-slate-200 text-right">{selected.provider}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="text-slate-400">ID</span>
                  <span className="text-slate-200 font-mono text-xs text-right truncate max-w-[200px]">
                    {selected.id}
                  </span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="text-slate-400">Drift Status</span>
                  <span
                    className={`text-right px-2 py-0.5 rounded text-xs ${
                      selected.drift_status === "security"
                        ? "bg-red-500/20 text-red-400"
                        : selected.drift_status === "functional"
                        ? "bg-orange-500/20 text-orange-400"
                        : selected.drift_status === "cosmetic"
                        ? "bg-yellow-500/20 text-yellow-400"
                        : "bg-emerald-500/20 text-emerald-400"
                    }`}
                  >
                    {selected.drift_status}
                  </span>
                </div>
                {selected.compliance_violations > 0 && (
                  <div className="flex justify-between gap-2">
                    <span className="text-slate-400">Violations</span>
                    <span className="text-red-400 font-semibold text-right">
                      {selected.compliance_violations}
                    </span>
                  </div>
                )}
                {selected.monthly_cost && (
                  <div className="flex justify-between gap-2">
                    <span className="text-slate-400">Monthly Cost</span>
                    <span className="text-slate-200 font-mono text-right">
                      ${selected.monthly_cost.toFixed(2)}
                    </span>
                  </div>
                )}
              </div>

              {/* Show overlay highlights if node is in highlight map */}
              {highlightMap[selected.id] && (
                <div className="mt-3 pt-3 border-t border-slate-800">
                  <div className="text-xs font-semibold text-slate-400 mb-1">
                    {overlay === "blast" ? "Blast Impact" : "Compliance Status"}
                  </div>
                  {overlay === "blast" && (
                    <div className="text-xs space-y-1">
                      <div>
                        Type:{" "}
                        <span
                          className={
                            highlightMap[selected.id].type === "blast-direct"
                              ? "text-red-400"
                              : "text-orange-400"
                          }
                        >
                          {highlightMap[selected.id].type === "blast-direct"
                            ? "Direct (1 hop)"
                            : "Transitive (2+ hops)"}
                        </span>
                      </div>
                      {highlightMap[selected.id].severity && (
                        <div>
                          Severity:{" "}
                          <span className="font-mono">
                            {highlightMap[selected.id].severity}
                          </span>
                        </div>
                      )}
                    </div>
                  )}
                  {overlay === "compliance" && (
                    <div className="text-xs">
                      <span
                        className={
                          highlightMap[selected.id].type === "compliance-critical"
                            ? "text-red-400 font-semibold"
                            : "text-yellow-400"
                        }
                      >
                        {highlightMap[selected.id].type === "compliance-critical"
                          ? "⚠ Critical violation"
                          : "Violation detected"}
                      </span>
                    </div>
                  )}
                </div>
              )}
            </div>
          ) : (
            <div className="text-center py-12 text-slate-500 text-sm">
              <Cloud className="w-8 h-8 mx-auto mb-3 opacity-50" />
              Click a resource to see details
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

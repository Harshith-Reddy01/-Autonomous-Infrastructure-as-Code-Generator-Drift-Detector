"use client";
import { useState } from "react";
import { useQuery, useMutation } from "@tanstack/react-query";
import ReactDiffViewer, { DiffMethod } from "react-diff-viewer-continued";
import { GitBranch, RefreshCw, Zap } from "lucide-react";
import toast from "react-hot-toast";
import { api } from "@/lib";

export default function Drift() {
  const [selected, setSelected] = useState<any>(null);
  const [filter, setFilter] = useState("all");
  const { data: events, refetch } = useQuery({ queryKey: ["drift-events", filter], queryFn: () => api.get(`/api/v1/drift/events${filter !== "all" ? `?severity=${filter}` : ""}`).then(r => r.data), refetchInterval: 30000 });
  const { data: summary } = useQuery({ queryKey: ["drift-summary"], queryFn: () => api.get("/api/v1/drift/summary").then(r => r.data) });
  const detect = useMutation({ mutationFn: () => api.post("/api/v1/drift/detect?background=false"), onSuccess: (r) => { toast.success(`Created ${r.data.events_created} events`); refetch(); } });

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-3xl font-bold">Drift Detection</h1>
        <div className="flex gap-2">
          <button onClick={() => refetch()} className="px-4 py-2 bg-slate-800 hover:bg-slate-700 rounded-lg flex items-center gap-2"><RefreshCw className="w-4 h-4" /> Refresh</button>
          <button onClick={() => detect.mutate()} disabled={detect.isPending} className="px-4 py-2 bg-blue-600 hover:bg-blue-700 rounded-lg flex items-center gap-2"><Zap className="w-4 h-4" /> {detect.isPending ? "Detecting..." : "Detect Now"}</button>
        </div>
      </div>
      <div className="grid grid-cols-4 gap-3">
        {["security", "functional", "cosmetic", "total"].map((k) => (
          <div key={k} className="bg-slate-900 border border-slate-800 rounded-lg p-4">
            <div className="text-xs text-slate-400 uppercase">{k}</div>
            <div className="text-2xl font-bold mt-1">{k === "total" ? summary?.total_events || 0 : summary?.by_severity?.[k] || 0}</div>
          </div>
        ))}
      </div>
      <div className="flex gap-2">
        {["all", "security", "functional", "cosmetic"].map(f => (
          <button key={f} onClick={() => setFilter(f)} className={`px-3 py-1.5 text-sm rounded ${filter === f ? "bg-blue-600" : "bg-slate-800"}`}>{f}</button>
        ))}
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-slate-900 border border-slate-800 rounded-lg max-h-[600px] overflow-y-auto">
          {events?.map((e: any) => (
            <button key={e.id} onClick={() => setSelected(e)} className={`w-full text-left p-4 hover:bg-slate-800/50 border-b border-slate-800 ${selected?.id === e.id ? "bg-slate-800" : ""}`}>
              <div className="flex items-center gap-2">
                <span className={`px-2 py-0.5 text-xs rounded ${e.severity === "security" ? "bg-red-500/20 text-red-400" : e.severity === "functional" ? "bg-orange-500/20 text-orange-400" : "bg-yellow-500/20 text-yellow-400"}`}>{e.severity}</span>
                <span className="font-medium text-sm">{e.attribute_name}</span>
              </div>
              <div className="text-xs text-slate-500 mt-1">{new Date(e.detected_at).toLocaleString()}</div>
            </button>
          ))}
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-4 max-h-[600px] overflow-y-auto">
          {selected ? (
            <ReactDiffViewer oldValue={JSON.stringify(selected.declared_value, null, 2)} newValue={JSON.stringify(selected.actual_value, null, 2)} splitView={false} compareMethod={DiffMethod.WORDS} useDarkTheme />
          ) : <div className="text-center py-12 text-slate-500 text-sm">Select an event</div>}
        </div>
      </div>
    </div>
  );
}

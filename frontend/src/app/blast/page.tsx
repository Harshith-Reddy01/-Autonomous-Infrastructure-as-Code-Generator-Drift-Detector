"use client";
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { DollarSign, FileUp, Loader2, Sparkles, TrendingDown, TrendingUp } from "lucide-react";
import toast from "react-hot-toast";
import { api, formatCurrency } from "@/lib";

export default function Blast() {
  const [plan, setPlan] = useState("");
  const [result, setResult] = useState<any>(null);
  const predict = useMutation({
    mutationFn: (p: any) => api.post("/api/v1/analysis/blast-radius", { plan_json: p, include_cost: true }),
    onSuccess: (r) => { setResult(r.data); toast.success(`${r.data.affected_resources.length} affected`); },
    onError: () => toast.error("GNN service unavailable"),
  });

  const handleFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]; if (!f) return;
    const t = await f.text();
    let p: any; try { p = JSON.parse(t); } catch { p = { raw: t }; }
    setPlan(JSON.stringify(p, null, 2));
    predict.mutate(p);
  };

  return (
    <div className="space-y-6">
      <h1 className="text-3xl font-bold">Blast Radius Predictor</h1>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-4 space-y-3">
          <h2 className="font-semibold">Terraform Plan</h2>
          <label className="flex items-center justify-center gap-2 px-4 py-6 bg-slate-800 border-2 border-dashed border-slate-700 rounded-lg cursor-pointer">
            <FileUp className="w-5 h-5" /> Upload plan.json
            <input type="file" accept=".json" onChange={handleFile} className="hidden" />
          </label>
          <textarea value={plan} onChange={(e) => setPlan(e.target.value)} placeholder='{"resource_changes": [...]}' className="w-full h-64 bg-slate-950 border border-slate-700 rounded p-3 font-mono text-xs" />
          <button onClick={() => predict.mutate(plan ? JSON.parse(plan) : {})} disabled={predict.isPending} className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-blue-600 hover:bg-blue-700 rounded-lg">
            {predict.isPending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />} Predict
          </button>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-4 space-y-4 max-h-[800px] overflow-y-auto">
          {result ? (
            <>
              <div className="grid grid-cols-3 gap-2 text-center">
                <div className="bg-slate-800 rounded p-3"><div className="text-xs text-slate-400">Confidence</div><div className="text-2xl font-bold text-blue-400">{(result.confidence * 100).toFixed(0)}%</div></div>
                <div className="bg-slate-800 rounded p-3"><div className="text-xs text-slate-400">Graph Size</div><div className="text-2xl font-bold">{result.graph_size}</div></div>
                <div className="bg-slate-800 rounded p-3"><div className="text-xs text-slate-400">Affected</div><div className="text-2xl font-bold text-amber-400">{result.affected_resources.length}</div></div>
              </div>
              {result.cost_impact && (
                <div className="bg-slate-800/50 rounded-lg p-4">
                  <div className="flex items-center gap-2 text-sm text-slate-300 mb-2"><DollarSign className="w-4 h-4" /> Cost Impact</div>
                  <div className="flex items-center gap-2">
                    {result.cost_impact.monthly_delta >= 0 ? <TrendingUp className="w-5 h-5 text-red-400" /> : <TrendingDown className="w-5 h-5 text-emerald-400" />}
                    <span className={`text-2xl font-bold ${result.cost_impact.monthly_delta >= 0 ? "text-red-400" : "text-emerald-400"}`}>{result.cost_impact.monthly_delta >= 0 ? "+" : ""}{formatCurrency(result.cost_impact.monthly_delta)}/mo</span>
                  </div>
                </div>
              )}
              {result.summary && <div className="bg-slate-800/50 rounded-lg p-4"><div className="flex items-center gap-2 text-sm text-slate-300 mb-2"><Sparkles className="w-4 h-4" /> AI Summary</div><p className="text-sm">{result.summary}</p></div>}
              <div>
                <div className="text-sm text-slate-300 mb-2">Top Affected</div>
                <div className="space-y-1.5">
                  {result.affected_resources.slice(0, 20).map((r: any) => (
                    <div key={r.resource_id} className="bg-slate-800/50 rounded p-2 text-xs flex items-center justify-between">
                      <div><div className="font-mono">{r.resource_name}</div><div className="text-slate-500">{r.resource_type} · hop {r.distance}</div></div>
                      <div className="flex items-center gap-2">
                        <span className={`px-1.5 py-0.5 rounded text-[10px] ${r.severity === "critical" ? "bg-red-500/20 text-red-400" : "bg-slate-700"}`}>{r.severity}</span>
                        <div className="w-16 h-1.5 bg-slate-700 rounded-full overflow-hidden"><div className="h-full bg-orange-500" style={{ width: `${r.disruption_probability * 100}%` }} /></div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </>
          ) : <div className="text-center py-12 text-slate-500">Upload a plan to predict impact</div>}
        </div>
      </div>
    </div>
  );
}

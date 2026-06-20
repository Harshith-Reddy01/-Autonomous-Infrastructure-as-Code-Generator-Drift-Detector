
"use client";
import { useQuery } from "@tanstack/react-query";
import { Activity, AlertTriangle, CheckCircle, Cloud, DollarSign, GitBranch, Shield, Sparkles } from "lucide-react";
import Link from "next/link";
import { analysisApi, api, formatCurrency } from "@/lib";

export default function Dashboard() {
  const { data: drift } = useQuery({ queryKey: ["drift"], queryFn: () => api.get("/api/v1/drift/summary").then(r => r.data), refetchInterval: 60000 });
  const { data: compliance } = useQuery({ queryKey: ["compliance"], queryFn: () => api.get("/api/v1/compliance/summary").then(r => r.data) });
  const { data: cost } = useQuery({ queryKey: ["cost"], queryFn: () => api.get("/api/v1/analysis/cost/summary").then(r => r.data) });
  const { data: accounts } = useQuery({ queryKey: ["accounts"], queryFn: () => api.get("/api/v1/infrastructure/cloud-accounts").then(r => r.data) });
  const { data: scans } = useQuery({ queryKey: ["scans"], queryFn: () => api.get("/api/v1/infrastructure/scans?limit=5").then(r => r.data) });

  // Feeds the existing /analysis/llm/summary endpoint with the dashboard's own
  // cost / drift / compliance summaries so it can produce one combined readout.
  const { data: aiSummary, isFetching: aiSummaryLoading } = useQuery({
    queryKey: ["ai-summary", cost?.current_monthly, drift?.total_events, compliance?.overall_score],
    queryFn: () => analysisApi.llmSummary({ plan_json: { cost, drift, compliance }, context: "general" }).then(r => r.data),
    enabled: !!cost && !!drift && !!compliance,
    staleTime: 5 * 60 * 1000,
  });

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-3xl font-bold">Dashboard</h1>
          <p className="text-slate-400 mt-1">Monitoring {accounts?.length || 0} accounts</p>
        </div>
        <Link href="/topology" className="px-4 py-2 bg-blue-600 hover:bg-blue-700 rounded-lg font-medium">View Topology →</Link>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <KPI title="Monthly Spend" value={cost ? formatCurrency(cost.current_monthly) : "—"} delta={cost ? `+${formatCurrency(cost.delta)}` : null} icon={<DollarSign className="w-5 h-5" />} color="emerald" />
        <KPI title="Drift Events" value={drift?.total_events?.toString() || "0"} delta={drift?.by_severity?.security ? `${drift.by_severity.security} security` : null} icon={<GitBranch className="w-5 h-5" />} color="amber" />
        <KPI title="Compliance Score" value={compliance ? `${compliance.overall_score?.toFixed(0)}%` : "—"} delta={compliance?.critical_findings ? `${compliance.critical_findings.length} critical` : null} icon={<Shield className="w-5 h-5" />} color="blue" />
        <KPI title="Active Scans" value={scans?.filter((s: any) => s.status === "running").length?.toString() || "0"} delta={`${scans?.length || 0} total`} icon={<Activity className="w-5 h-5" />} color="purple" />
      </div>
      {(aiSummaryLoading || aiSummary) && (
        <div className="bg-gradient-to-br from-indigo-500/10 to-purple-600/5 border border-indigo-500/20 rounded-lg p-6">
          <h2 className="text-lg font-semibold mb-3 flex items-center gap-2"><Sparkles className="w-5 h-5" /> AI Summary</h2>
          {aiSummaryLoading && !aiSummary ? (
            <div className="text-sm text-slate-400">Generating summary…</div>
          ) : (
            <>
              <p className="text-sm text-slate-300">{aiSummary.summary}</p>
              <div className="flex items-center gap-2 mt-3">
                <span className={`text-xs px-2 py-1 rounded font-medium ${riskColorMap[aiSummary.risk_assessment?.toUpperCase()] || "bg-slate-500/20 text-slate-400"}`}>
                  {aiSummary.risk_assessment} risk
                </span>
              </div>
              {aiSummary.recommendations?.length > 0 && (
                <ul className="mt-3 space-y-1 text-xs text-slate-400 list-disc list-inside">
                  {aiSummary.recommendations.map((r: string, i: number) => <li key={i}>{r}</li>)}
                </ul>
              )}
            </>
          )}
        </div>
      )}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
          <h2 className="text-lg font-semibold mb-4 flex items-center gap-2"><Cloud className="w-5 h-5" /> Cloud Spend by Provider</h2>
          <div className="grid grid-cols-3 gap-4">
            {cost && Object.entries(cost.by_provider || {}).map(([p, v]: [string, any]) => (
              <div key={p} className="bg-slate-800/50 rounded-lg p-4">
                <div className="text-sm text-slate-400 uppercase">{p}</div>
                <div className="text-2xl font-bold mt-1">{formatCurrency(v)}</div>
                <div className="text-xs text-slate-500">/ month</div>
              </div>
            ))}
          </div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
          <h2 className="text-lg font-semibold mb-4">Recent Scans</h2>
          <div className="space-y-2">
            {scans?.map((scan: any) => (
              <div key={scan.id} className="flex items-center justify-between p-3 bg-slate-800/50 rounded">
                <div>
                  <div className="font-medium text-sm capitalize">{scan.provider} · {scan.scan_type}</div>
                  <div className="text-xs text-slate-500">{scan.resource_count} resources · {new Date(scan.created_at).toLocaleString()}</div>
                </div>
                <span className={`px-2 py-1 text-xs rounded ${scan.status === "completed" ? "bg-emerald-500/20 text-emerald-400" : scan.status === "running" ? "bg-blue-500/20 text-blue-400" : "bg-slate-500/20 text-slate-400"}`}>{scan.status}</span>
              </div>
            )) || <div className="text-center py-8 text-slate-500 text-sm"><AlertTriangle className="w-6 h-6 mx-auto mb-2 opacity-50" />No scans yet</div>}
          </div>
        </div>
      </div>
    </div>
  );
}

const riskColorMap: Record<string, string> = {
  CRITICAL: "bg-red-500/20 text-red-400",
  HIGH: "bg-orange-500/20 text-orange-400",
  MEDIUM: "bg-amber-500/20 text-amber-400",
  LOW: "bg-emerald-500/20 text-emerald-400",
};
 
function KPI({ title, value, delta, icon, color }: any) {
  const colorMap: Record<string, string> = { emerald: "from-emerald-500/10 to-emerald-600/5 border-emerald-500/20", amber: "from-amber-500/10 to-amber-600/5 border-amber-500/20", blue: "from-blue-500/10 to-blue-600/5 border-blue-500/20", purple: "from-purple-500/10 to-purple-600/5 border-purple-500/20" };
  return (
    <div className={`bg-gradient-to-br ${colorMap[color]} border rounded-lg p-5`}>
      <div className="flex items-center justify-between">
        <span className="text-sm text-slate-300 font-medium">{title}</span>
        <div className="opacity-70">{icon}</div>
      </div>
      <div className="text-3xl font-bold mt-3">{value}</div>
      {delta && <div className="text-xs mt-1 opacity-80">{delta}</div>}
    </div>
  );
}
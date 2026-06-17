"use client";
import { useQuery } from "@tanstack/react-query";
import { Area, AreaChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Award, Download, Shield, ShieldAlert, ShieldCheck } from "lucide-react";
import { api } from "@/lib";

export default function Compliance() {
  const { data: summary } = useQuery({ queryKey: ["compliance"], queryFn: () => api.get("/api/v1/compliance/summary").then(r => r.data), refetchInterval: 300000 });
  const trendData = summary?.trend?.map((t: any) => ({ date: new Date(t.date).toLocaleDateString(), score: t.score })) || [];
  const pieData = Object.entries(summary?.by_provider || {}).map(([n, v]: [string, any]) => ({ name: n.toUpperCase(), value: Number(v) }));
  const COLORS = ["#10b981", "#f59e0b", "#3b82f6"];
  const scoreColor = (s: number) => s >= 80 ? "text-emerald-400" : s >= 60 ? "text-amber-400" : "text-red-400";

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-3xl font-bold">Compliance Dashboard</h1>
        <button className="flex items-center gap-2 px-4 py-2 bg-slate-800 rounded-lg"><Download className="w-4 h-4" /> Export</button>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
          <div className="flex items-center gap-2 text-slate-400 text-sm"><Award className="w-4 h-4" /> Overall</div>
          <div className={`text-5xl font-bold mt-3 ${scoreColor(summary?.overall_score || 0)}`}>{summary?.overall_score?.toFixed(0) || 0}%</div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
          <div className="flex items-center gap-2 text-slate-400 text-sm"><ShieldAlert className="w-4 h-4" /> Critical</div>
          <div className="text-5xl font-bold mt-3 text-red-400">{summary?.critical_findings?.length || 0}</div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
          <div className="flex items-center gap-2 text-slate-400 text-sm"><ShieldCheck className="w-4 h-4" /> Frameworks</div>
          <div className="text-5xl font-bold mt-3 text-blue-400">{Object.keys(summary?.by_framework || {}).length}</div>
        </div>
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
          <h2 className="font-semibold mb-4">Score Trend</h2>
          <ResponsiveContainer width="100%" height={250}>
            <AreaChart data={trendData}>
              <defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="5%" stopColor="#3b82f6" stopOpacity={0.8} /><stop offset="95%" stopColor="#3b82f6" stopOpacity={0} /></linearGradient></defs>
              <CartesianGrid strokeDasharray="3 3" stroke="#334155" />
              <XAxis dataKey="date" stroke="#94a3b8" fontSize={11} />
              <YAxis stroke="#94a3b8" domain={[0, 100]} fontSize={11} />
              <Tooltip contentStyle={{ backgroundColor: "#1e293b", border: "1px solid #334155" }} />
              <Area type="monotone" dataKey="score" stroke="#3b82f6" fillOpacity={1} fill="url(#g)" />
            </AreaChart>
          </ResponsiveContainer>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
          <h2 className="font-semibold mb-4">By Provider</h2>
          <ResponsiveContainer width="100%" height={250}>
            <PieChart>
              <Pie data={pieData} cx="50%" cy="50%" labelLine={false} label={({ name, value }: any) => `${name}: ${value.toFixed(0)}%`} outerRadius={80} dataKey="value">
                {pieData.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
              </Pie>
              <Tooltip contentStyle={{ backgroundColor: "#1e293b", border: "1px solid #334155" }} />
            </PieChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
}

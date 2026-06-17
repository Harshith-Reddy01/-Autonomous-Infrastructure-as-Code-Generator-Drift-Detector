"use client";
import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { DollarSign, TrendingDown, TrendingUp } from "lucide-react";
import { api, formatCurrency } from "@/lib";

export default function Cost() {
  const { data } = useQuery({ queryKey: ["cost"], queryFn: () => api.get("/api/v1/analysis/cost/summary").then(r => r.data) });
  const byServiceData = data ? Object.entries(data.by_service || {}).map(([name, value]: [string, any]) => ({ name, value: Number(value) })) : [];

  return (
    <div className="space-y-6">
      <h1 className="text-3xl font-bold">Cost Analysis</h1>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
          <div className="flex items-center gap-2 text-slate-400 text-sm"><DollarSign className="w-4 h-4" /> Current</div>
          <div className="text-4xl font-bold mt-3">{data ? formatCurrency(data.current_monthly) : "—"}</div>
          <div className="text-xs text-slate-500">monthly</div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
          <div className="flex items-center gap-2 text-slate-400 text-sm"><TrendingUp className="w-4 h-4" /> Projected</div>
          <div className="text-4xl font-bold mt-3">{data ? formatCurrency(data.projected_monthly) : "—"}</div>
          <div className="text-xs text-slate-500">monthly</div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
          <div className="flex items-center gap-2 text-slate-400 text-sm"><TrendingDown className="w-4 h-4" /> Delta</div>
          <div className={`text-4xl font-bold mt-3 ${data && data.delta >= 0 ? "text-red-400" : "text-emerald-400"}`}>{data ? (data.delta >= 0 ? "+" : "") + formatCurrency(data.delta) : "—"}</div>
          <div className="text-xs text-slate-500">vs current</div>
        </div>
      </div>
      <div className="bg-slate-900 border border-slate-800 rounded-lg p-6">
        <h2 className="font-semibold mb-4">By Service</h2>
        <ResponsiveContainer width="100%" height={400}>
          <BarChart data={byServiceData}>
            <CartesianGrid strokeDasharray="3 3" stroke="#334155" />
            <XAxis dataKey="name" stroke="#94a3b8" fontSize={11} angle={-45} textAnchor="end" height={80} />
            <YAxis stroke="#94a3b8" fontSize={11} />
            <Tooltip contentStyle={{ backgroundColor: "#1e293b", border: "1px solid #334155" }} />
            <Bar dataKey="value" fill="#3b82f6" />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

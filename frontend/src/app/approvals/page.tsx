"use client";
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Clock, X, RefreshCw } from "lucide-react";
import toast from "react-hot-toast";
import { useAuthStore, canApprove, approvalApi } from "@/lib";
import type { Approval } from "@/lib";

export default function Approvals() {
  const qc = useQueryClient();
  const { user } = useAuthStore();
  const [status, setStatus] = useState<string>("pending");

  const { data, isLoading, refetch } = useQuery<Approval[]>({
    queryKey: ["approvals", status],
    queryFn: async () => {
      const list = await approvalApi.list(status === "all" ? undefined : status);
      const fullApprovals = await Promise.all(
        list.data.map((a) => approvalApi.get(a.id).then((r) => r.data))
      );
      return fullApprovals;
    },
    refetchInterval: 30000,
  });

  const review = useMutation({
    mutationFn: (v: { id: string; status: "approved" | "rejected" | "changes_requested"; comments?: string }) =>
      approvalApi.review(v.id, { status: v.status, comments: v.comments }),
    onSuccess: () => {
      toast.success("Done");
      qc.invalidateQueries({ queryKey: ["approvals"] });
    },
    onError: () => toast.error("Review failed"),
  });

  const canReview = user ? canApprove(user.role) : false;

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-3xl font-bold">Approval Workflow</h1>
        <button
          onClick={() => refetch()}
          className="px-4 py-2 bg-slate-800 rounded-lg flex items-center gap-2"
        >
          <RefreshCw className="w-4 h-4" /> Refresh
        </button>
      </div>

      <div className="flex gap-2">
        {["all", "pending", "approved", "rejected"].map((s) => (
          <button
            key={s}
            onClick={() => setStatus(s)}
            className={`px-3 py-1.5 text-sm rounded ${
              status === s ? "bg-blue-600" : "bg-slate-800"
            }`}
          >
            {s}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {isLoading ? (
          <div className="col-span-2 text-center py-12 text-slate-500">Loading approvals...</div>
        ) : data?.length === 0 ? (
          <div className="col-span-2 text-center py-12 bg-slate-900 border border-slate-800 rounded-lg">
            <p className="text-slate-400">No approvals found</p>
          </div>
        ) : (
          data?.map((a) => {
            // Use any cast to access augmented fields from GET /approvals/{id}
            const augmented = a as any;
            return (
              <div
                key={a.id}
                className="bg-slate-900 border border-slate-800 rounded-lg p-5 space-y-3"
              >
                <div className="flex items-start justify-between">
                  <h3 className="font-semibold">{a.title}</h3>
                  <span
                    className={`px-2 py-1 text-xs rounded whitespace-nowrap ${
                      a.status === "pending"
                        ? "bg-blue-500/20 text-blue-400"
                        : a.status === "approved"
                        ? "bg-emerald-500/20 text-emerald-400"
                        : a.status === "rejected"
                        ? "bg-red-500/20 text-red-400"
                        : "bg-amber-500/20 text-amber-400"
                    }`}
                  >
                    {a.status.replace("_", " ")}
                  </span>
                </div>

                {a.description && <p className="text-sm text-slate-400">{a.description}</p>}

                {augmented.cost_estimate && (
                  <div className="text-sm bg-slate-800/50 rounded p-2">
                    <span className="text-slate-400">Cost: </span>
                    <span
                      className={
                        augmented.cost_estimate.monthly_delta >= 0
                          ? "text-red-400"
                          : "text-emerald-400"
                      }
                    >
                      {augmented.cost_estimate.monthly_delta >= 0 ? "+" : ""}
                      {formatCurrency(augmented.cost_estimate.monthly_delta)}/mo
                    </span>
                  </div>
                )}

                {augmented.blast_radius && (
                  <div className="text-sm bg-slate-800/50 rounded p-2">
                    <span className="text-slate-400">Impact: </span>
                    {augmented.blast_radius.affected_count} resources (
                    {(augmented.blast_radius.confidence * 100).toFixed(0)}% confidence)
                  </div>
                )}

                <div className="text-xs text-slate-500">
                  by <span className="text-slate-300 font-medium">{a.requested_by}</span> ·{" "}
                  {new Date(a.created_at).toLocaleString()}
                </div>

                {a.reviewed_by && (
                  <div className="text-xs text-slate-500">
                    reviewed by{" "}
                    <span className="text-slate-300 font-medium">{a.reviewed_by}</span>
                    {a.decision_at && ` on ${new Date(a.decision_at).toLocaleString()}`}
                  </div>
                )}

                {a.review_comments && (
                  <div className="text-sm bg-slate-800/50 rounded p-2 italic text-slate-300">
                    "{a.review_comments}"
                  </div>
                )}

                {augmented.llm_summary && (
                  <div className="text-sm bg-slate-800/50 rounded p-2 italic">
                    {augmented.llm_summary}
                  </div>
                )}

                {a.comments && a.comments.length > 0 && (
                  <div className="space-y-1">
                    <div className="text-xs font-semibold text-slate-400">Comments:</div>
                    {a.comments.map((c) => (
                      <div key={c.id} className="text-xs bg-slate-800/30 rounded p-2">
                        <span className="text-slate-300 font-medium">{c.user}:</span> {c.comment}
                      </div>
                    ))}
                  </div>
                )}

                {canReview && a.status === "pending" && (
                  <div className="flex gap-2 pt-2">
                    <button
                      onClick={() => review.mutate({ id: a.id, status: "approved" })}
                      disabled={review.isPending}
                      className="flex-1 px-3 py-2 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 rounded text-sm flex items-center justify-center gap-1"
                    >
                      <Check className="w-4 h-4" /> Approve
                    </button>
                    <button
                      onClick={() => {
                        const c = prompt("Comments:");
                        if (c) review.mutate({ id: a.id, status: "changes_requested", comments: c });
                      }}
                      disabled={review.isPending}
                      className="flex-1 px-3 py-2 bg-amber-600 hover:bg-amber-700 disabled:opacity-50 rounded text-sm flex items-center justify-center gap-1"
                    >
                      <Clock className="w-4 h-4" /> Changes
                    </button>
                    <button
                      onClick={() => review.mutate({ id: a.id, status: "rejected" })}
                      disabled={review.isPending}
                      className="flex-1 px-3 py-2 bg-red-600 hover:bg-red-700 disabled:opacity-50 rounded text-sm flex items-center justify-center gap-1"
                    >
                      <X className="w-4 h-4" /> Reject
                    </button>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

function formatCurrency(v: number): string {
  return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(v);
}

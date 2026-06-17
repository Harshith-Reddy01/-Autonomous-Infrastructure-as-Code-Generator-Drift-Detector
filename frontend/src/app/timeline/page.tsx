"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Activity, Clock } from "lucide-react";
import ReactDiffViewer, { DiffMethod } from "react-diff-viewer-continued";
import { api, formatRelativeTime } from "@/lib";

export default function Timeline() {
  const { data: snapshots } = useQuery({
    queryKey: ["timeline"],
    queryFn: () =>
      api.get("/api/v1/infrastructure/timeline").then((r) => r.data),
  });

  const [selected, setSelected] = useState<string | null>(null);

  const { data: diff } = useQuery({
    queryKey: ["diff", selected],
    queryFn: () =>
      api
        .get(`/api/v1/infrastructure/timeline/${selected}/diff`)
        .then((r) => r.data),
    enabled: !!selected,
  });

  return (
    <div className="space-y-6">
      <h1 className="text-3xl font-bold">Infrastructure Timeline</h1>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Snapshots Panel */}
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-4 max-h-[700px] overflow-y-auto">
          <h2 className="font-semibold mb-3 flex items-center gap-2">
            <Clock className="w-4 h-4" />
            Snapshots
          </h2>

          {snapshots?.map((s: any) => (
            <button
              key={s.id}
              onClick={() => setSelected(s.id)}
              className={`w-full text-left p-3 border-b border-slate-800 hover:bg-slate-800/50 ${
                selected === s.id ? "bg-slate-800" : ""
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium">
                  {s.resource_count} resources
                </span>
                <span className="text-xs text-slate-500">
                  {formatRelativeTime(s.valid_from)}
                </span>
              </div>

              <div className="text-xs text-slate-500 mt-1">
                {s.changed_by || "system"} · {s.change_reason || "scan"}
              </div>
            </button>
          ))}
        </div>

        {/* Diff Panel */}
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-4 max-h-[700px] overflow-y-auto">
          {diff ? (
            <>
              <h3 className="font-semibold mb-3">Diff</h3>

              <div className="grid grid-cols-3 gap-2 mb-4 text-center text-sm">
                <div className="bg-emerald-500/10 rounded p-2">
                  <div className="text-emerald-400 font-bold">
                    +{diff.resources_added}
                  </div>
                  <div className="text-xs">added</div>
                </div>

                <div className="bg-amber-500/10 rounded p-2">
                  <div className="text-amber-400 font-bold">
                    ~{diff.resources_modified}
                  </div>
                  <div className="text-xs">modified</div>
                </div>

                <div className="bg-red-500/10 rounded p-2">
                  <div className="text-red-400 font-bold">
                    -{diff.resources_removed}
                  </div>
                  <div className="text-xs">removed</div>
                </div>
              </div>

              {/* Modified Resources */}
              {diff.diff_data?.modified &&
                diff.diff_data.modified.length > 0 && (
                  <div className="space-y-3">
                    <div className="text-xs font-semibold text-amber-400 mb-2">
                      Modified Resources (
                      {diff.diff_data.modified.length})
                    </div>

                    {diff.diff_data.modified.map(
                      (m: any, idx: number) => {
                        const oldObj: Record<string, any> = {};
                        const newObj: Record<string, any> = {};

                        Object.entries(m.changes || {}).forEach(
                          ([key, change]: [string, any]) => {
                            oldObj[key] = change.old;
                            newObj[key] = change.new;
                          }
                        );

                        return (
                          <div
                            key={idx}
                            className="mb-3 bg-slate-800/30 rounded p-2"
                          >
                            <div className="text-xs font-mono text-slate-400 mb-1 flex items-center justify-between">
                              <span>
                                {m.name || m.external_id}
                              </span>

                              <span className="text-amber-400">
                                {
                                  Object.keys(
                                    m.changes || {}
                                  ).length
                                }{" "}
                                change(s)
                              </span>
                            </div>

                            {Object.keys(oldObj).length > 0 ? (
                              <div className="rounded border border-slate-700 overflow-hidden">
                                <ReactDiffViewer
                                  oldValue={JSON.stringify(
                                    oldObj,
                                    null,
                                    2
                                  )}
                                  newValue={JSON.stringify(
                                    newObj,
                                    null,
                                    2
                                  )}
                                  splitView={false}
                                  compareMethod={
                                    DiffMethod.WORDS
                                  }
                                  useDarkTheme
                                  hideLineNumbers
                                />
                              </div>
                            ) : (
                              <div className="text-xs text-slate-500 italic">
                                No attribute changes
                              </div>
                            )}
                          </div>
                        );
                      }
                    )}
                  </div>
                )}

              {/* Added Resources */}
              {diff.diff_data?.added &&
                diff.diff_data.added.length > 0 && (
                  <div className="mt-4">
                    <div className="text-xs font-semibold text-emerald-400 mb-2">
                      Added Resources (
                      {diff.diff_data.added.length})
                    </div>

                    <div className="space-y-1 max-h-40 overflow-y-auto">
                      {diff.diff_data.added
                        .slice(0, 10)
                        .map((r: any, idx: number) => (
                          <div
                            key={idx}
                            className="bg-emerald-500/5 border border-emerald-500/20 rounded p-2 text-xs font-mono"
                          >
                            <span className="text-emerald-400">
                              +
                            </span>{" "}
                            {r.name || r.external_id}{" "}
                            <span className="text-slate-500">
                              ({r.type})
                            </span>
                          </div>
                        ))}

                      {diff.diff_data.added.length > 10 && (
                        <div className="text-xs text-slate-500 text-center">
                          ... and{" "}
                          {diff.diff_data.added.length - 10} more
                        </div>
                      )}
                    </div>
                  </div>
                )}

              {/* Removed Resources */}
              {diff.diff_data?.removed &&
                diff.diff_data.removed.length > 0 && (
                  <div className="mt-4">
                    <div className="text-xs font-semibold text-red-400 mb-2">
                      Removed Resources (
                      {diff.diff_data.removed.length})
                    </div>

                    <div className="space-y-1 max-h-40 overflow-y-auto">
                      {diff.diff_data.removed
                        .slice(0, 10)
                        .map((r: any, idx: number) => (
                          <div
                            key={idx}
                            className="bg-red-500/5 border border-red-500/20 rounded p-2 text-xs font-mono"
                          >
                            <span className="text-red-400">
                              -
                            </span>{" "}
                            {r.name || r.external_id}{" "}
                            <span className="text-slate-500">
                              ({r.type})
                            </span>
                          </div>
                        ))}

                      {diff.diff_data.removed.length > 10 && (
                        <div className="text-xs text-slate-500 text-center">
                          ... and{" "}
                          {diff.diff_data.removed.length - 10} more
                        </div>
                      )}
                    </div>
                  </div>
                )}

              {/* Empty State */}
              {(!diff.diff_data?.modified ||
                diff.diff_data.modified.length === 0) &&
                (!diff.diff_data?.added ||
                  diff.diff_data.added.length === 0) &&
                (!diff.diff_data?.removed ||
                  diff.diff_data.removed.length === 0) && (
                  <div className="text-center py-8 text-slate-500 text-sm">
                    No changes detected between snapshots
                  </div>
                )}
            </>
          ) : (
            <div className="text-center py-12 text-slate-500">
              <Activity className="w-8 h-8 mx-auto mb-2 opacity-50" />
              Select a snapshot
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
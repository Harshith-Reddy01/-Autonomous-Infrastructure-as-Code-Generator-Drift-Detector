"use client";
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { FileCode, Plus, Save, Trash2 } from "lucide-react";
import toast from "react-hot-toast";
import { api, canAuthorPolicies, useAuthStore } from "@/lib";
const Monaco = dynamic(() => import("@monaco-editor/react"), { ssr: false });

const TEMPLATES: Record<string, string> = {
  "no-public-s3": `package iac.violation\ndeny[msg] { r := input.resources[_]; r.type == "aws_s3_bucket"; r.attributes.acl == "public-read"; msg := sprintf("S3 bucket '%s' is public", [r.name]) }`,
  "imdsv2": `package iac.violation\ndeny[msg] { r := input.resources[_]; r.type == "aws_instance"; r.attributes.metadata_options.http_tokens != "required"; msg := sprintf("EC2 '%s' needs IMDSv2", [r.name]) }`,
  "encrypted": `package iac.violation\ndeny[msg] { r := input.resources[_]; r.type == "aws_s3_bucket"; not r.attributes.server_side_encryption_configuration; msg := sprintf("S3 '%s' must be encrypted", [r.name]) }`,
};

export default function Policies() {
  const qc = useQueryClient();
  const { user } = useAuthStore();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const canAuthor = user ? canAuthorPolicies(user.role) : false;
  const { data: policies } = useQuery({ queryKey: ["policies"], queryFn: () => api.get("/api/v1/policies").then(r => r.data) });
  const create = useMutation({ mutationFn: (d: any) => api.post("/api/v1/policies", d), onSuccess: (r) => { toast.success("Created"); qc.invalidateQueries({ queryKey: ["policies"] }); setSelectedId(r.data.id); } });
  const save = useMutation({ mutationFn: (v: any) => api.put(`/api/v1/policies/${v.id}`, { rego_content: v.content }), onSuccess: () => { toast.success("Saved"); qc.invalidateQueries({ queryKey: ["policies"] }); } });
  const del = useMutation({ mutationFn: (id: string) => api.delete(`/api/v1/policies/${id}`), onSuccess: () => { toast.success("Deleted"); qc.invalidateQueries({ queryKey: ["policies"] }); setSelectedId(null); } });
  const test = useMutation({ mutationFn: (v: any) => api.post("/api/v1/policies/test", { rego_content: v.content, input_data: v.input }), onSuccess: (r) => toast.success(`${r.data.violations.length} violations`) });

  return (
    <div className="h-full flex flex-col">
      <div className="flex items-center justify-between mb-4">
        <h1 className="text-3xl font-bold">Policy Authoring</h1>
        {canAuthor && <button onClick={() => { const n = prompt("Policy name:"); if (n) create.mutate({ name: n, rego_content: TEMPLATES["no-public-s3"], severity: "medium" }); }} className="flex items-center gap-2 px-4 py-2 bg-blue-600 rounded-lg"><Plus className="w-4 h-4" /> New</button>}
      </div>
      <div className="flex-1 grid grid-cols-12 gap-4 min-h-0">
        <div className="col-span-3 bg-slate-900 border border-slate-800 rounded-lg overflow-y-auto">
          {policies?.map((p: any) => (
            <button key={p.id} onClick={() => { setSelectedId(p.id); setContent(p.rego_content); }} className={`w-full text-left p-3 border-b border-slate-800 hover:bg-slate-800/50 ${selectedId === p.id ? "bg-slate-800" : ""}`}>
              <div className="flex items-center justify-between"><span className="font-medium text-sm">{p.name}</span><span className="text-xs text-slate-500">v{p.version}</span></div>
              <div className="text-xs text-slate-500">{p.severity}</div>
            </button>
          ))}
        </div>
        <div className="col-span-9 grid grid-rows-2 gap-4 min-h-0">
          <div className="bg-slate-900 border border-slate-800 rounded-lg overflow-hidden flex flex-col">
            <div className="flex items-center justify-between p-2 border-b border-slate-800">
              <select onChange={(e) => e.target.value && setContent(TEMPLATES[e.target.value])} className="text-xs bg-slate-800 border border-slate-700 rounded px-2 py-1">
                <option value="">📋 Template</option>
                {Object.entries(TEMPLATES).map(([k]) => <option key={k} value={k}>{k}</option>)}
              </select>
              {canAuthor && selectedId && (
                <div className="flex gap-1">
                  <button onClick={() => save.mutate({ id: selectedId, content })} className="flex items-center gap-1 px-2 py-1 bg-emerald-600 rounded text-xs"><Save className="w-3 h-3" /> Save</button>
                  <button onClick={() => { if (confirm("Delete?")) del.mutate(selectedId); }} className="p-1.5 bg-red-600 rounded"><Trash2 className="w-3 h-3" /></button>
                </div>
              )}
            </div>
            <div className="flex-1">
              <Monaco value={content} onChange={(v) => setContent(v || "")} language="plaintext" theme="vs-dark" options={{ readOnly: !canAuthor, minimap: { enabled: false }, fontSize: 13 }} />
            </div>
          </div>
          <div className="bg-slate-900 border border-slate-800 rounded-lg p-4 flex flex-col">
            <div className="flex items-center justify-between mb-2">
              <h3 className="text-sm font-semibold">Test Policy</h3>
              <button onClick={() => test.mutate({ content, input: { resources: [{ type: "aws_s3_bucket", name: "test", attributes: { acl: "public-read" } }] } })} className="px-3 py-1 bg-blue-600 rounded text-xs">Run Test</button>
            </div>
            <pre className="flex-1 bg-slate-950 rounded p-2 text-xs font-mono overflow-auto">{test.data ? JSON.stringify(test.data, null, 2) : "Click Run Test"}</pre>
          </div>
        </div>
      </div>
    </div>
  );
}

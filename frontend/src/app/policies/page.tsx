"use client";
import { useState, useEffect } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { Plus, Save, Trash2, Play, Loader2 } from "lucide-react";
import toast from "react-hot-toast";
import { policyApi, canAuthorPolicies, useAuthStore } from "@/lib";
import type { Policy, PolicyTestResponse } from "@/lib";
 
const Monaco = dynamic(() => import("@monaco-editor/react"), { ssr: false });
 
// ── Templates ─────────────────────────────────────────────────
const TEMPLATES: Record<string, { rego: string; input: object }> = {
  "no-public-s3": {
    rego: `package iac.violation
 
deny[msg] {
  r := input.resources[_]
  r.type == "aws_s3_bucket"
  r.attributes.acl == "public-read"
  msg := sprintf("S3 bucket '%s' is publicly accessible", [r.name])
}`,
    input: {
      resources: [
        { name: "public-bucket", type: "aws_s3_bucket", attributes: { acl: "public-read" } },
        { name: "private-bucket", type: "aws_s3_bucket", attributes: { acl: "private" } },
      ],
    },
  },
  "imdsv2": {
    rego: `package iac.violation
 
deny[msg] {
  r := input.resources[_]
  r.type == "aws_instance"
  r.attributes.metadata_options.http_tokens != "required"
  msg := sprintf("EC2 instance '%s' must enforce IMDSv2", [r.name])
}`,
    input: {
      resources: [
        { name: "web-server", type: "aws_instance", attributes: { metadata_options: { http_tokens: "optional" } } },
        { name: "secure-server", type: "aws_instance", attributes: { metadata_options: { http_tokens: "required" } } },
      ],
    },
  },
  "encrypted-s3": {
    rego: `package iac.violation
 
deny[msg] {
  r := input.resources[_]
  r.type == "aws_s3_bucket"
  not r.attributes.server_side_encryption_configuration
  msg := sprintf("S3 bucket '%s' must have server-side encryption", [r.name])
}`,
    input: {
      resources: [
        { name: "plain-bucket", type: "aws_s3_bucket", attributes: {} },
        {
          name: "enc-bucket", type: "aws_s3_bucket",
          attributes: { server_side_encryption_configuration: { rule: { apply_server_side_encryption_by_default: { sse_algorithm: "AES256" } } } },
        },
      ],
    },
  },
  "no-public-rds": {
    rego: `package iac.violation
 
deny[msg] {
  r := input.resources[_]
  r.type == "aws_db_instance"
  r.attributes.publicly_accessible == true
  msg := sprintf("RDS instance '%s' must not be publicly accessible", [r.name])
}`,
    input: {
      resources: [
        { name: "prod-db", type: "aws_db_instance", attributes: { publicly_accessible: true } },
        { name: "internal-db", type: "aws_db_instance", attributes: { publicly_accessible: false } },
      ],
    },
  },
  "ssh-open": {
    rego: `package iac.violation
 
deny[msg] {
  r := input.resources[_]
  r.type == "aws_security_group"
  rule := r.attributes.ingress[_]
  rule.from_port <= 22
  rule.to_port >= 22
  rule.cidr_blocks[_] == "0.0.0.0/0"
  msg := sprintf("Security group '%s' allows SSH from 0.0.0.0/0", [r.name])
}`,
    input: {
      resources: [
        { name: "open-sg", type: "aws_security_group", attributes: { ingress: [{ from_port: 22, to_port: 22, cidr_blocks: ["0.0.0.0/0"] }] } },
        { name: "safe-sg", type: "aws_security_group", attributes: { ingress: [{ from_port: 22, to_port: 22, cidr_blocks: ["10.0.0.0/8"] }] } },
      ],
    },
  },
};
 
const DEFAULT_TEMPLATE = TEMPLATES["no-public-s3"];
 
function guessInput(rego: string): string {
  const match = rego.match(/r\.type\s*==\s*"([^"]+)"/);
  const type = match?.[1] ?? "aws_s3_bucket";
  return JSON.stringify({ resources: [{ name: "test-resource", type, attributes: {} }] }, null, 2);
}
 
// ── Component ─────────────────────────────────────────────────
export default function Policies() {
  const qc = useQueryClient();
  const { user } = useAuthStore();
  const canAuthor = user ? canAuthorPolicies(user.role) : false;
 
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const [testInput, setTestInput] = useState(JSON.stringify(DEFAULT_TEMPLATE.input, null, 2));
  const [testInputError, setTestInputError] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<PolicyTestResponse | null>(null);
  const [testPending, setTestPending] = useState(false);
 
  // ── List ──────────────────────────────────────────────────────
  const { data: policies, isLoading: listLoading } = useQuery<Policy[]>({
    queryKey: ["policies"],
    queryFn: () => policyApi.list().then((r) => r.data),
  });
 
  // ── Fetch single policy (has rego_content now) ─────────────────
  const { data: policyDetail, isFetching: policyLoading } = useQuery<Policy>({
    queryKey: ["policy", selectedId],
    queryFn: () => policyApi.get(selectedId!).then((r) => r.data),
    enabled: !!selectedId,
    staleTime: 0,
  });
 
  // react-query v5 removed onSuccess from useQuery, so load the editor
  // whenever fresh policy data comes back instead.
  useEffect(() => {
     if (!selectedId) {
    setContent("");
    setTestResult(null);
    return;
    }
      if (policyDetail && policyDetail.id === selectedId) {
    setContent(policyDetail.rego_content);
    setTestInput(guessInput(policyDetail.rego_content));
    setTestResult(null);
    setTestInputError(null);
    }
  }, [policyDetail, selectedId]);
 
  // ── Mutations ─────────────────────────────────────────────────
  const create = useMutation({
    mutationFn: (name: string) =>
      policyApi.create({ name, rego_content: DEFAULT_TEMPLATE.rego, severity: "medium" }),
    onSuccess: (r) => {
      toast.success("Policy created");
      qc.invalidateQueries({ queryKey: ["policies"] });
      // Select the new policy — onSuccess of the get query will load rego into editor
      // But since we know the rego (we just sent it), set it directly too
      setSelectedId(r.data.id);
      setContent(DEFAULT_TEMPLATE.rego);
      setTestInput(JSON.stringify(DEFAULT_TEMPLATE.input, null, 2));
      setTestResult(null);
    },
    onError: () => toast.error("Failed to create policy"),
  });
 
  const save = useMutation({
    mutationFn: () => policyApi.update(selectedId!, { rego_content: content }),
    onSuccess: () => {
      toast.success("Saved");
      qc.invalidateQueries({ queryKey: ["policies"] });
      qc.invalidateQueries({ queryKey: ["policy", selectedId] });
    },
    onError: () => toast.error("Save failed"),
  });
 
  const del = useMutation({
    mutationFn: () => policyApi.delete(selectedId!),
    onSuccess: () => {
      toast.success("Deleted");
      qc.invalidateQueries({ queryKey: ["policies"] });
      setSelectedId(null);
      setContent("");
      setTestInput(JSON.stringify(DEFAULT_TEMPLATE.input, null, 2));
      setTestResult(null);
    },
    onError: () => toast.error("Delete failed"),
  });
 
  // ── Test ──────────────────────────────────────────────────────
  async function handleRunTest() {
    setTestInputError(null);
    if (!content.trim()) { toast.error("No rego content to test"); return; }
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(testInput);
    } catch {
      setTestInputError("Invalid JSON — fix before running.");
      return;
    }
    setTestPending(true);
    try {
      const res = await policyApi.test({ rego_content: content, input_data: parsed });
      setTestResult(res.data);
    } catch (e: any) {
      toast.error(e?.response?.data?.detail ?? "Test failed");
      setTestResult(null);
    } finally {
      setTestPending(false);
    }
  }
 
  // ── Template load ─────────────────────────────────────────────
  function loadTemplate(key: string) {
    if (!key || !TEMPLATES[key]) return;
    const t = TEMPLATES[key];
    setContent(t.rego);
    setTestInput(JSON.stringify(t.input, null, 2));
    setTestResult(null);
    setTestInputError(null);
  }
 
  const violationCount = testResult?.violations?.length ?? 0;
  const regoError = testResult && !testResult.valid && (testResult.errors?.length ?? 0) > 0;
  const editorLoading = policyLoading && !!selectedId;
 
  return (
    <div className="h-full flex flex-col">
      <div className="flex items-center justify-between mb-4">
        <h1 className="text-3xl font-bold">Policy Authoring</h1>
        {canAuthor && (
          <button
            onClick={() => { const n = prompt("Policy name:"); if (n?.trim()) create.mutate(n.trim()); }}
            disabled={create.isPending}
            className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-700 disabled:opacity-50 rounded-lg font-medium transition"
          >
            <Plus className="w-4 h-4" />
            {create.isPending ? "Creating…" : "New"}
          </button>
        )}
      </div>
 
      <div className="flex-1 grid grid-cols-12 gap-4 min-h-0">
        {/* Policy list */}
        <div className="col-span-3 bg-slate-900 border border-slate-800 rounded-lg overflow-y-auto">
          {listLoading && (
            <div className="p-4 text-sm text-slate-500 text-center flex items-center justify-center gap-2">
              <Loader2 className="w-4 h-4 animate-spin" /> Loading…
            </div>
          )}
          {!listLoading && !policies?.length && (
            <div className="p-4 text-sm text-slate-500 text-center">No policies — click New</div>
          )}
          {policies?.map((p) => (
            <button
              key={p.id}
              onClick={() => setSelectedId(p.id)}
              className={`w-full text-left p-3 border-b border-slate-800 hover:bg-slate-800/50 transition ${selectedId === p.id ? "bg-slate-800" : ""}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-sm truncate">{p.name}</span>
                <span className="text-xs text-slate-500 shrink-0">v{p.version}</span>
              </div>
              <div className="flex items-center gap-2 mt-0.5">
                <span className="text-xs text-slate-500">{p.severity}</span>
                {!p.enabled && <span className="text-xs text-amber-500">disabled</span>}
              </div>
            </button>
          ))}
        </div>
 
        {/* Editor + test */}
        <div className="col-span-9 grid grid-rows-2 gap-4 min-h-0">
          {/* Editor */}
          <div className="bg-slate-900 border border-slate-800 rounded-lg overflow-hidden flex flex-col">
            <div className="flex items-center justify-between px-3 py-2 border-b border-slate-800 shrink-0">
              <select
                defaultValue=""
                onChange={(e) => { loadTemplate(e.target.value); e.target.value = ""; }}
                className="text-xs bg-slate-800 border border-slate-700 rounded px-2 py-1 text-slate-200"
              >
                <option value="" disabled>📋 Load template…</option>
                {Object.keys(TEMPLATES).map((k) => (
                  <option key={k} value={k}>{k}</option>
                ))}
              </select>
              {canAuthor && (
                <div className="flex gap-1.5">
                  <button
                    onClick={() => save.mutate()}
                    disabled={!selectedId || save.isPending || editorLoading}
                    className="flex items-center gap-1 px-2.5 py-1 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-40 rounded text-xs font-medium transition"
                  >
                    <Save className="w-3 h-3" />
                    {save.isPending ? "Saving…" : "Save"}
                  </button>
                  <button
                    onClick={() => { if (confirm("Delete this policy?")) del.mutate(); }}
                    disabled={!selectedId || del.isPending}
                    className="p-1.5 bg-red-600 hover:bg-red-700 disabled:opacity-40 rounded transition"
                    title="Delete"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>
              )}
            </div>
 
            <div className="flex-1 min-h-0 relative">
              {editorLoading && (
                <div className="absolute inset-0 z-10 flex items-center justify-center bg-slate-900/80">
                  <Loader2 className="w-5 h-5 animate-spin text-slate-400" />
                </div>
              )}
              {!content && !selectedId ? (
                <div className="h-full flex items-center justify-center text-slate-600 text-sm select-none">
                  Select a policy or load a template to begin
                </div>
              ) : (
                <Monaco
                  value={content}
                  onChange={(v) => setContent(v ?? "")}
                  language="plaintext"
                  theme="vs-dark"
                  options={{ readOnly: !canAuthor || editorLoading, minimap: { enabled: false }, fontSize: 13, scrollBeyondLastLine: false, wordWrap: "on" }}
                />
              )}
            </div>
          </div>
 
          {/* Test panel */}
          <div className="bg-slate-900 border border-slate-800 rounded-lg p-4 flex flex-col gap-3 min-h-0">
            <div className="flex items-center justify-between shrink-0">
              <div className="flex items-center gap-2">
                <h3 className="text-sm font-semibold">Test Policy</h3>
                {testResult && !regoError && (
                  <span className={`text-xs px-2 py-0.5 rounded font-medium ${violationCount > 0 ? "bg-red-500/20 text-red-400" : "bg-emerald-500/20 text-emerald-400"}`}>
                    {violationCount > 0 ? `${violationCount} violation${violationCount !== 1 ? "s" : ""}` : "✓ No violations"}
                  </span>
                )}
                {regoError && (
                  <span className="text-xs px-2 py-0.5 rounded bg-amber-500/20 text-amber-400 font-medium">Rego error</span>
                )}
              </div>
              <button
                onClick={handleRunTest}
                disabled={testPending || !content.trim()}
                className="flex items-center gap-1.5 px-3 py-1.5 bg-blue-600 hover:bg-blue-700 disabled:opacity-50 rounded text-xs font-medium transition"
              >
                {testPending ? <Loader2 className="w-3 h-3 animate-spin" /> : <Play className="w-3 h-3" />}
                {testPending ? "Running…" : "Run Test"}
              </button>
            </div>
 
            <div className="flex-1 grid grid-cols-2 gap-3 min-h-0">
              <div className="flex flex-col gap-1 min-h-0">
                <div className="text-xs text-slate-400 font-medium shrink-0">Input JSON</div>
                <textarea
                  value={testInput}
                  onChange={(e) => { setTestInput(e.target.value); setTestInputError(null); }}
                  spellCheck={false}
                  className="flex-1 bg-slate-950 border border-slate-700 rounded p-2 text-xs font-mono resize-none focus:outline-none focus:border-blue-500 text-slate-200 min-h-0"
                  placeholder='{ "resources": [ ... ] }'
                />
                {testInputError && <div className="text-xs text-red-400 shrink-0">{testInputError}</div>}
              </div>
              <div className="flex flex-col gap-1 min-h-0">
                <div className="text-xs text-slate-400 font-medium shrink-0">Result</div>
                <pre className="flex-1 bg-slate-950 border border-slate-700 rounded p-2 text-xs font-mono overflow-auto text-slate-200 min-h-0">
                  {testPending ? "Running…" : testResult ? JSON.stringify(testResult, null, 2) : "Results will appear here after Run Test"}
                </pre>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
 




"use client";
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Copy, Download, FileCode, Loader2, Sparkles } from "lucide-react";
import toast from "react-hot-toast";
import { api } from "@/lib";

const EXAMPLES = [
  "Create a highly available VPC with 3 public subnets, 3 private subnets, an EKS cluster, and RDS PostgreSQL",
  "Deploy a static website with S3 bucket, CloudFront, and Route53",
  "Build a serverless API with Lambda, API Gateway, and DynamoDB",
];

export default function NLToIaC() {
  const [input, setInput] = useState("");
  const [provider, setProvider] = useState("aws");
  const [result, setResult] = useState<any>(null);
  const generate = useMutation({
    mutationFn: () => api.post("/api/v1/nl-to-iac", { description: input, provider, generate_terraform: true, generate_pulumi: true }),
    onSuccess: (r) => { setResult(r.data); toast.success("Generated"); },
    onError: () => toast.error("Generation failed"),
  });

  const copy = (text: string) => { navigator.clipboard.writeText(text); toast.success("Copied"); };

  return (
    <div className="space-y-6">
      <h1 className="text-3xl font-bold">Natural Language → IaC</h1>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-4 space-y-3">
          <h2 className="font-semibold">Describe your infrastructure</h2>
          <div className="flex gap-2">
            {["aws", "gcp", "azure"].map(p => (
              <button key={p} onClick={() => setProvider(p)} className={`px-3 py-1.5 text-sm rounded ${provider === p ? "bg-blue-600" : "bg-slate-800"}`}>{p.toUpperCase()}</button>
            ))}
          </div>
          <textarea value={input} onChange={(e) => setInput(e.target.value)} placeholder="Create a highly available VPC with 3 public subnets, 3 private subnets, an EKS cluster, and RDS PostgreSQL..." className="w-full h-40 bg-slate-950 border border-slate-700 rounded p-3 text-sm" />
          <div className="space-y-1">
            <div className="text-xs text-slate-500">Examples:</div>
            {EXAMPLES.map(e => <button key={e} onClick={() => setInput(e)} className="block text-xs text-blue-400 hover:underline text-left">{e}</button>)}
          </div>
          <button onClick={() => generate.mutate()} disabled={!input || generate.isPending} className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-blue-600 hover:bg-blue-700 disabled:opacity-50 rounded-lg">
            {generate.isPending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />} Generate IaC
          </button>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-lg p-4 space-y-3 max-h-[800px] overflow-y-auto">
          {result ? (
            <>
              {result.warnings?.length > 0 && (
                <div className="bg-amber-500/10 border border-amber-500/30 rounded p-2 text-sm">
                  <div className="font-semibold text-amber-400">Warnings:</div>
                  {result.warnings.map((w: string, i: number) => <div key={i} className="text-xs">• {w}</div>)}
                </div>
              )}
              {result.terraform_hcl && (
                <div>
                  <div className="flex items-center justify-between mb-2">
                    <h3 className="font-semibold text-sm">Terraform HCL</h3>
                    <button onClick={() => copy(result.terraform_hcl)} className="p-1 hover:bg-slate-800 rounded"><Copy className="w-3 h-3" /></button>
                  </div>
                  <pre className="bg-slate-950 rounded p-3 text-xs font-mono overflow-x-auto max-h-64">{result.terraform_hcl}</pre>
                </div>
              )}
              {result.pulumi_typescript && (
                <div>
                  <div className="flex items-center justify-between mb-2">
                    <h3 className="font-semibold text-sm">Pulumi TypeScript</h3>
                    <button onClick={() => copy(result.pulumi_typescript)} className="p-1 hover:bg-slate-800 rounded"><Copy className="w-3 h-3" /></button>
                  </div>
                  <pre className="bg-slate-950 rounded p-3 text-xs font-mono overflow-x-auto max-h-64">{result.pulumi_typescript}</pre>
                </div>
              )}
              {result.validation_report && (
                <div className="bg-slate-800/50 rounded p-3 text-xs">
                  <div className="font-semibold mb-1">Validation:</div>
                  <div>Valid: {result.validation_report.valid ? "✓" : "✗"}</div>
                  <div>Resources: {result.validation_report.resource_count}</div>
                </div>
              )}
            </>
          ) : <div className="text-center py-12 text-slate-500"><FileCode className="w-8 h-8 mx-auto mb-2 opacity-50" />Enter a description and generate</div>}
        </div>
      </div>
    </div>
  );
}
